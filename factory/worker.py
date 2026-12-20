"""Background simulation runner.

Pulls QUEUED rows from SQLite, groups them into multi-simulations (same type,
instrumentType, region, delay, language: the API's rule), POSTs them, polls with
Retry-After, stores metrics + checks (+ PnL and an approximate 2Y Sharpe), and
pauses on the daily-limit reserve or when biometric sign-in is needed.

Crash-safe: the simulation URL is written to the row before polling, so after a
restart RUNNING rows are re-polled instead of re-simulated.
"""
from __future__ import annotations

import csv
import json
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field

from .tagging import PLATFORM_TAG
from . import store, updater
from .brain import BrainClient, BrainError, NeedsBiometrics, NotSignedIn, parse_records
from .config import BASE_SETTINGS, DATA_DIR, SUPER_DEFAULTS
from .gates import two_year_sharpe

TERMINAL_OK = {"COMPLETE", "WARNING"}
TERMINAL_BAD = {"ERROR", "FAIL", "TIMEOUT", "CANCELLED"}


@dataclass
class RunnerSettings:
    slots: int = 6                  # max concurrent simulation requests; the runner learns BRAIN's real cap from 429s
    multi_size: int = 8             # alphas per multi-simulation (2..10); 1 = singles
    reserve: int = 20               # stop when X-Ratelimit-Remaining would fall below this
    wait_for_reset: bool = True     # sleep until the daily reset instead of stopping
    fetch_pnl: bool = True          # pull the PnL recordset to compute 2Y Sharpe
    name_on_platform: bool = True   # PATCH alpha name/tags on BRAIN: tag "Alpha Factory" + batch, idea as description
    batch_filter: str = ""          # only run this batch ('' = all)


@dataclass
class InFlight:
    url: str
    row_ids: list[int]
    next_poll: float = 0.0
    started: float = field(default_factory=time.time)
    resumed: bool = False           # picked up from a saved link after a restart


@dataclass
class WorkerState:
    running: bool = False
    message: str = "Idle."
    paused_reason: str = ""         # '', 'biometrics', 'signin', 'limit', 'error'
    persona_url: str = ""
    started_at: float = 0.0
    done_this_run: int = 0
    in_flight: int = 0
    last_error: str = ""
    error_at: float = 0.0
    history: list = field(default_factory=list)


def sim_key(settings: dict, kind: str | None = "REGULAR") -> tuple:
    # BRAIN multi-sims need one type, and also one simulationMode (QUICK and FULL can't share a request)
    return ((kind or "REGULAR").upper(), settings.get("instrumentType", "EQUITY"), settings.get("region"),
            int(settings.get("delay", 1)), settings.get("language", "FASTEXPR"),
            str(settings.get("simulationMode") or BASE_SETTINGS.get("simulationMode", "")).upper())


SLOT_PROBE_S = 180   # seconds between attempts to raise a learned concurrency cap by one
RESUME_STALL_S = 20 * 60         # a resumed sim not finished 20 min after the restart is treated as lost
FLIGHT_STALL_S = 2 * 3600         # any sim still unfinished after 2 h is treated as stuck


def investability_metrics(is_: dict) -> dict:
    """With Max Trade OFF, BRAIN adds an investability-constrained block (the alpha as if Max Trade were ON).
    The key name isn't documented, so take any dict under "is" whose key mentions investability."""
    out: dict = {}
    for k, v in (is_ or {}).items():
        if isinstance(v, dict) and "investab" in k.lower():
            for name in ("sharpe", "fitness", "returns", "turnover", "drawdown", "margin"):
                if isinstance(v.get(name), (int, float)):
                    out[f"ic_{name}"] = v[name]
            if out:
                out["ic_key"] = k
            break
    return out


def is_super(row: dict) -> bool:
    return (row.get("kind") or "REGULAR").upper() == "SUPER"


def build_payload(row: dict) -> dict:
    s = dict(BASE_SETTINGS)
    if is_super(row):
        # Shape from the official API doc + ace_lib.generate_alpha(alpha_type="SUPER").
        s.pop("simulationMode", None)
        s.update(SUPER_DEFAULTS)
        s.update(row["settings"])
        s.pop("simulationMode", None)
        return {"type": "SUPER", "settings": s, "combo": row["expression"], "selection": row.get("selection") or ""}
    s.update(row["settings"])
    return {"type": "REGULAR", "settings": s, "regular": row["expression"]}


class Worker:
    def __init__(self, client: BrainClient, db_path=None):
        self.client = client
        self.db = db_path
        self.cfg = RunnerSettings()
        try:   # settings sent by Claude (set_runner) survive restarts
            saved = store.kv_get("runner_cfg", {}, path=db_path) or {}
            self.cfg.slots = int(saved.get("slots", self.cfg.slots))
            self.cfg.multi_size = int(saved.get("multi_size", self.cfg.multi_size))
        except Exception:  # noqa: BLE001
            pass
        self.state = WorkerState()
        self._stop = threading.Event()
        self._abandon = threading.Event()
        self._thread: threading.Thread | None = None
        self._flights: list[InFlight] = []

    # -- control ------------------------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            if self._stop.is_set() and not self._abandon.is_set():      # Start while stopping: cancel the stop
                self._stop.clear()
                self.state.message = "Running again: the stop was cancelled."
            return
        self._stop.clear()
        self._abandon.clear()
        self.state.running = True
        self.state.paused_reason = ""
        self.state.persona_url = ""
        self.state.started_at = time.time()
        self.state.done_this_run = 0
        self.state.message = "Starting..."
        self._thread = threading.Thread(target=self._run, name="alpha-factory-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop sending new sims. Running sims keep their URL and resume next start."""
        self._stop.set()
        self.state.message = "Stopping: no new sims will be sent. Running ones are saved and resume on next Start."

    def stopping(self) -> bool:
        return self.alive() and self._stop.is_set()

    def force_stop(self) -> None:
        """End the runner now without waiting for running sims. Their rows stay RUNNING with the saved BRAIN link,
        so the next Start picks them up (and gives up on any that never finish)."""
        self._stop.set()
        self._abandon.set()
        self.state.message = "Force stopping..."

    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def cancel_queued(self, batch: str | None = None) -> int:
        rows = store.list_alphas(["QUEUED"], batch=batch or None, path=self.db)
        for r in rows:
            store.update_alpha(r["id"], status="CANCELLED", path=self.db)
        return len(rows)

    # -- main loop ----------------------------------------------------------
    def _log(self, msg: str, level: str = "INFO") -> None:
        self.state.message = msg
        store.log(msg, level, path=self.db)

    def _run(self) -> None:
        try:
            self._resume_running()
            while True:
                try:
                    if self._abandon.is_set():
                        n = sum(len(f.row_ids) for f in self._flights)
                        self._flights = []
                        self._log(f"Force stopped. {n} running sim(s) are saved and resume on the next Start.", "WARN")
                        break
                    stopping = self._stop.is_set()
                    if not stopping:
                        self._fill_slots()
                    self._poll_flights()
                    self.state.in_flight = len(self._flights)
                    if not self._flights and (stopping or self._queue_empty()):
                        break
                    if self.state.paused_reason == "limit" and not self._flights:
                        if not self._wait_for_reset():
                            break
                    if updater.RESTART.is_set():
                        # Safe point: every running sim's BRAIN link is saved and resumes after the restart.
                        self._log("Restarting to finish an app update. Running sims resume after the restart.")
                        updater.restart_now(resume=True)
                    time.sleep(1.0)
                except BrainError as e:
                    if "Network error" not in str(e):
                        raise
                    # Internet or power blip: keep the saved sims and keep trying.
                    self.state.paused_reason = "network"
                    self._log("No internet connection. Retrying in 60 s; running sims are saved.", "WARN")
                    for _ in range(60):
                        if self._stop.is_set():
                            break
                        time.sleep(1.0)
                    self.state.paused_reason = ""
                    if self._stop.is_set() and not self._flights:
                        break
            if not self.state.paused_reason:
                self._log(f"Finished. {self.state.done_this_run} sims completed this run.")
        except NeedsBiometrics as e:
            self.state.paused_reason = "biometrics"
            self.state.persona_url = e.url
            self._log("Paused: BRAIN asks for a biometric check. Open Connect, finish it, then Start again.", "WARN")
        except NotSignedIn as e:
            self.state.paused_reason = "signin"
            self._log(f"Paused: not signed in ({e}). Open Connect.", "WARN")
        except Exception as e:  # keep the UI alive, show what happened
            self.state.paused_reason = "error"
            self.state.error_at = time.time()
            self.state.last_error = repr(e)
            self._log(f"Runner stopped on an unexpected error: {e!r}", "ERROR")
        finally:
            self.state.running = False
            self.state.in_flight = len(self._flights)

    def _queue_empty(self) -> bool:
        return not store.list_alphas(["QUEUED"], batch=self.cfg.batch_filter or None, limit=1, path=self.db)

    def _resume_running(self) -> None:
        self._flights = []
        groups: dict[str, list[int]] = defaultdict(list)
        for r in sorted(store.list_alphas(["RUNNING"], path=self.db), key=lambda r: r["id"]):
            if r.get("sim_url"):
                groups[r["sim_url"]].append(r["id"])
        for url, ids in groups.items():
            self._flights.append(InFlight(url, ids, resumed=True))
        if groups:
            self._log(f"Resuming {sum(map(len, groups.values()))} sims that were running before the restart.")

    def _remaining(self) -> int | None:
        rl = self.client.ratelimit or store.kv_get("ratelimit", {}, path=self.db) or {}
        if not rl or "remaining" not in rl:
            return None
        # ratelimit reset passed -> unknown again
        if rl.get("seen_at") and rl.get("reset_s") and time.time() > rl["seen_at"] + rl["reset_s"]:
            return None
        return int(rl["remaining"])

    def _wait_for_reset(self) -> bool:
        rl = self.client.ratelimit or store.kv_get("ratelimit", {}, path=self.db) or {}
        if not self.cfg.wait_for_reset:
            self._log("Paused at the daily simulation reserve. Start again after the reset (EST midnight).", "WARN")
            return False
        until = (rl.get("seen_at") or time.time()) + (rl.get("reset_s") or 3600) + 30
        while time.time() < until and not self._stop.is_set():
            mins = int((until - time.time()) / 60)
            self.state.message = f"Daily limit reserve reached. Waiting {mins} min for the reset."
            time.sleep(10)
        if self._stop.is_set():
            return False
        self.client.ratelimit = {}
        self.state.paused_reason = ""
        return True

    def _fill_slots(self) -> None:
        if self.state.paused_reason == "limit":
            return
        now = time.time()
        if now < getattr(self, "_slot_block_until", 0):
            return
        cap = store.kv_get("slot_cap", None, path=self.db) or {}
        learned = int(cap.get("n", 0)) if isinstance(cap, dict) else 0
        # BRAIN's concurrency limit moves (it counts sims started in the browser too), so probe one more slot
        # every few minutes. A refused POST costs no simulation, so probing is free.
        if learned and learned < self.cfg.slots and now - float(cap.get("at", 0)) > SLOT_PROBE_S:
            learned += 1
            store.kv_set("slot_cap", {"n": learned, "at": now}, path=self.db)
        limit = max(1, min(self.cfg.slots, learned) if learned else self.cfg.slots)
        # resumed sims don't hold back new ones: if BRAIN still counts them it refuses the POST (free) and we wait
        while len([f for f in self._flights if not f.resumed]) < limit:
            queued = sorted(store.list_alphas(["QUEUED"], batch=self.cfg.batch_filter or None, limit=500,
                                              path=self.db), key=lambda r: r["id"])
            if not queued:
                return
            queued = self._round_robin(queued)
            key = sim_key(queued[0]["settings"], queued[0].get("kind"))
            size = max(1, min(10, self.cfg.multi_size))
            if str(queued[0]["settings"].get("universe", "")).upper().startswith("MINVOL"):
                size = min(size, 4)   # big universes: 8-alpha multi-sims hit BRAIN "too much resource" errors
            if is_super(queued[0]):
                size = 1              # BRAIN has no multi-simulation for SuperAlphas (ace_lib falls back to singles)
            group = [r for r in queued if sim_key(r["settings"], r.get("kind")) == key][:size]
            if len(group) == 1 and size > 1:
                pass  # a lone alpha goes as a single sim (multi needs 2..10)
            rem = self._remaining()
            if rem is not None and rem - len(group) < self.cfg.reserve:
                allowed = rem - self.cfg.reserve
                if allowed <= 0:
                    self.state.paused_reason = "limit"
                    self._log(f"Reserve reached: {rem} sims left today, reserve is {self.cfg.reserve}.", "WARN")
                    return
                group = group[:allowed]
            payloads = [build_payload(r) for r in group]
            url, status, body = self.client.start_simulation(payloads)
            text = json.dumps(body)[:400] if body else ""
            if url:
                for r in group:
                    store.update_alpha(r["id"], status="RUNNING", sim_url=url, progress=0.0, error=None,
                                       path=self.db)
                self._flights.append(InFlight(url, [r["id"] for r in group], time.time() + 2))
                self._log(f"Sent {len(group)} {'SuperAlpha' if key[0] == 'SUPER' else 'alpha(s)'} [{key[2]} D{key[3]}]. "
                          f"{'' if self._remaining() is None else str(self._remaining()) + ' sims left today.'}")
                continue
            if status == 429 or "LIMIT" in text.upper():
                if "CONCURRENT" in text.upper():
                    n = max(1, len(self._flights))
                    store.kv_set("slot_cap", {"n": n, "at": time.time()}, path=self.db)
                    self._slot_block_until = time.time() + 30
                    self._log(f"BRAIN allows {n} concurrent sims right now; using {n}.", "WARN")
                    return
                self.state.paused_reason = "limit"
                self._log(f"BRAIN refused: daily simulation limit ({text[:120]}).", "WARN")
                return
            # validation error -> mark these rows, keep going
            msg = _error_text(body) or f"HTTP {status}"
            if len(group) > 1 and "compatible settings" in msg.lower():
                for r in group[1:]:      # send the first alone next time; the rest stay queued
                    store.update_alpha(r["id"], status="QUEUED", error=None, path=self.db)
                group = group[:1]
                self._log(f"Multi-sim needed matching settings ({msg[:120]}); retrying one by one.", "WARN")
                payloads = [build_payload(group[0])]
                url, status, body = self.client.start_simulation(payloads)
                if url:
                    store.update_alpha(group[0]["id"], status="RUNNING", sim_url=url, progress=0.0, error=None,
                                       path=self.db)
                    self._flights.append(InFlight(url, [group[0]["id"]], time.time() + 2))
                    continue
                msg = _error_text(body) or f"HTTP {status}"
            for r in group:
                store.update_alpha(r["id"], status="ERROR", error=f"Rejected on submit: {msg}", path=self.db)
            self._log(f"BRAIN rejected {len(group)} alpha(s): {msg[:200]}", "WARN")
            if len(group) > 1:
                self._log("Tip: a multi-sim fails as a whole if one item is invalid. Requeue and set "
                          "'Alphas per request' to 1 to find the bad one.", "INFO")

    def _round_robin(self, queued: list[dict]) -> list[dict]:
        """Rotate between batches: each free slot serves the oldest row of the next batch in turn, so one big
        batch (e.g. slow SuperAlphas at 1 concurrent sim) can't stall every other batch. Within a batch, FIFO."""
        order: list[str] = []
        for r in queued:
            b = r.get("batch") or ""
            if b not in order:
                order.append(b)
        if len(order) < 2:
            return queued
        last = getattr(self, "_rr_last", None)
        nxt = order[(order.index(last) + 1) % len(order)] if last in order else order[0]
        self._rr_last = nxt
        return [r for r in queued if (r.get("batch") or "") == nxt] + [r for r in queued if (r.get("batch") or "") != nxt]

    def _drop_stalled(self, fl: InFlight) -> None:
        """A sim that never finishes (lost in a sign-in pause, or stuck on BRAIN) must not hold a slot forever:
        requeue its rows once, and mark them ERROR if they already stalled before."""
        self._flights.remove(fl)
        why = "resumed sim never finished" if fl.resumed else "sim still unfinished after 2 h"
        n_re = 0
        counts = store.kv_get("stall_counts", {}, path=self.db) or {}
        for rid in fl.row_ids:
            counts[str(rid)] = int(counts.get(str(rid), 0)) + 1
            if counts[str(rid)] >= 2:
                store.update_alpha(rid, status="ERROR", error=f"stalled twice ({why}); skipped", path=self.db)
            else:
                store.update_alpha(rid, status="QUEUED", sim_url=None, progress=0,
                                   error=f"stalled once ({why}); requeued", path=self.db)
                n_re += 1
        store.kv_set("stall_counts", counts, path=self.db)
        self._log(f"Gave up waiting on {len(fl.row_ids)} sim(s): {why}. Requeued {n_re}; the queue carries on.",
                  "WARN")

    def _poll_flights(self) -> None:
        now = time.time()
        for fl in list(self._flights):
            if now - fl.started > (RESUME_STALL_S if fl.resumed else FLIGHT_STALL_S):
                self._drop_stalled(fl)
                continue
            if now < fl.next_poll:
                continue
            pr = self.client.poll(fl.url)
            if not pr.done:
                fl.next_poll = time.time() + min(max(pr.retry_after, 1.0), 30.0)
                if pr.progress is not None:
                    for rid in fl.row_ids:
                        store.update_alpha(rid, progress=float(pr.progress), path=self.db)
                continue
            self._flights.remove(fl)
            data = pr.data or {}
            children = data.get("children")
            if children:
                self._finish_multi(fl, data, children)
            else:
                self._finish_one(fl.row_ids[0], data)
                for rid in fl.row_ids[1:]:
                    self._finish_one(rid, data)

    def _finish_multi(self, fl: InFlight, parent: dict, children: list) -> None:
        rows = {rid: store.get_alpha(rid, path=self.db) for rid in fl.row_ids}
        unmatched = list(fl.row_ids)
        child_data = []
        for c in children:
            cid = c if isinstance(c, str) else c.get("id")
            try:
                child_data.append(self.client.get_simulation(cid))
            except Exception as e:  # noqa: BLE001
                child_data.append({"status": "ERROR", "message": f"could not read child {cid}: {e}"})
        for i, cd in enumerate(child_data):
            expr = cd.get("regular")
            expr = expr.get("code") if isinstance(expr, dict) else expr
            rid = None
            if expr:
                norm = store.normalize_expression(expr)
                rid = next((r for r in unmatched if store.normalize_expression(rows[r]["expression"]) == norm), None)
            if rid is None and i < len(fl.row_ids) and fl.row_ids[i] in unmatched:
                rid = fl.row_ids[i]
            if rid is None:
                continue
            unmatched.remove(rid)
            self._finish_one(rid, cd)
        for rid in unmatched:
            msg = parent.get("message") or f"multi-simulation ended with status {parent.get('status')}"
            store.update_alpha(rid, status="ERROR", error=msg, path=self.db)
            self._retry_resource_error(rid, msg)
        self._requeue_cancelled_siblings(fl.row_ids)

    def _requeue_cancelled_siblings(self, row_ids: list[int]) -> None:
        """BRAIN cancels every child of a multi-sim when one child errors. Those siblings never ran,
        cost nothing, and deserve another go without the broken one."""
        rows = [store.get_alpha(rid, path=self.db) for rid in row_ids]
        cancelled = [r for r in rows if r and r["status"] == "ERROR" and "CANCELLED" in (r.get("error") or "")]
        real = [r for r in rows if r and r["status"] == "ERROR" and "CANCELLED" not in (r.get("error") or "")]
        if not cancelled or not real:
            return
        for r in cancelled:
            store.update_alpha(r["id"], status="QUEUED", error=None, sim_url=None, progress=0, path=self.db)
        self._log(f"{len(cancelled)} alphas were cancelled because {real[0].get('tag') or real[0]['id']} errored "
                  f"in the same multi-sim; re-queued them.", "WARN")

    def _finish_one(self, rid: int, data: dict) -> None:
        status = (data.get("status") or "").upper()
        alpha_id = data.get("alpha")
        if alpha_id and (status in TERMINAL_OK or not status):
            try:
                alpha = self.client.get_alpha(alpha_id)
            except BrainError as e:
                store.update_alpha(rid, status="ERROR", alpha_id=alpha_id, error=str(e), path=self.db)
                return
            is_ = alpha.get("is") or {}
            checks = is_.get("checks") or []
            metrics = {k: v for k, v in is_.items() if k != "checks" and not isinstance(v, (list, dict))}
            metrics.update(investability_metrics(is_))
            try:
                from .passed import pyramids_from_alpha
                metrics["pyramids"] = pyramids_from_alpha(alpha)
            except Exception:  # noqa: BLE001
                pass
            upd = dict(status="DONE", alpha_id=alpha_id, metrics=metrics, checks=checks, progress=1.0,
                       error=("WARNING: " + str(data.get("message"))) if status == "WARNING" and data.get("message") else None)
            if self.cfg.fetch_pnl:
                try:
                    pnl = parse_records(self.client.recordset(alpha_id, "pnl", max_wait=90))
                    if pnl:
                        upd["two_year_sharpe"] = two_year_sharpe(pnl)
                        _save_pnl(alpha_id, pnl)
                except Exception as e:  # noqa: BLE001
                    store.log(f"PnL fetch failed for {alpha_id}: {e}", "WARN", path=self.db)
            store.update_alpha(rid, path=self.db, **upd)
            self.state.done_this_run += 1
            if self.cfg.name_on_platform:
                row = store.get_alpha(rid, path=self.db)
                desc = " | ".join(x for x in [row.get("mechanism") or "", row.get("rationale") or ""] if x)[:500]
                tags = [PLATFORM_TAG] + [t for t in [row.get("batch")] if t]   # a new sim has no tags of its own
                try:
                    ok = self.client.set_properties(alpha_id, name=row.get("tag") or f"AF{rid}", tags=tags,
                                                    description=desc, kind=row.get("kind") or "REGULAR")
                    if not ok and desc:      # some accounts reject descriptions: keep the label at least
                        self.client.set_properties(alpha_id, name=row.get("tag") or f"AF{rid}", tags=tags)
                except Exception:  # noqa: BLE001
                    pass
            return
        msg = _error_text(data) or f"simulation ended with status {status or 'UNKNOWN'}"
        loc = data.get("location")
        if isinstance(loc, dict) and loc:
            msg += f" (at {loc.get('property', '')} line {loc.get('line', '?')} chars {loc.get('start', '?')}-{loc.get('end', '?')})"
        store.update_alpha(rid, status="ERROR", error=msg, path=self.db)
        self._retry_resource_error(rid, msg)

    def _retry_resource_error(self, rid: int, msg: str) -> None:
        """BRAIN's 'took too much resource' is load, not a bad alpha: queue it again (max 2 retries)."""
        if "too much resource" not in (msg or "").lower():
            return
        tries = store.kv_get("resource_retries", {}, path=self.db) or {}
        n = int(tries.get(str(rid), 0))
        if n >= 2:
            return
        tries[str(rid)] = n + 1
        store.kv_set("resource_retries", tries, path=self.db)
        store.update_alpha(rid, status="QUEUED", error=None, sim_url=None, progress=0.0, path=self.db)
        self._log(f"Alpha {rid}: BRAIN ran out of resources; queued again (retry {n + 1}/2).", "WARN")


def _error_text(body) -> str:
    if not body:
        return ""
    if isinstance(body, list):
        return "; ".join(filter(None, (_error_text(b) for b in body)))
    if isinstance(body, dict):
        if body.get("message"):
            return str(body["message"])
        if body.get("detail"):
            return str(body["detail"])
        parts = []
        for k, v in body.items():
            if k.startswith("_"):
                parts.append(str(v))
            elif isinstance(v, (list, dict)):
                parts.append(f"{k}: {json.dumps(v)[:200]}")
        return "; ".join(parts)
    return str(body)


def _save_pnl(alpha_id: str, records: list[dict]) -> None:
    d = DATA_DIR / "pnl"
    d.mkdir(exist_ok=True)
    with open(d / f"{alpha_id}.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "pnl"])
        for r in records:
            w.writerow([r.get("date"), r.get("pnl")])


def load_pnl(alpha_id: str) -> list[dict]:
    p = DATA_DIR / "pnl" / f"{alpha_id}.csv"
    if not p.exists():
        return []
    with open(p) as f:
        return [{"date": r["date"], "pnl": float(r["pnl"])} for r in csv.DictReader(f) if r["pnl"] not in ("", "None")]
