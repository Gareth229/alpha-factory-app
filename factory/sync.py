"""GitHub sync: the app and Claude exchange files through one private repo.

    inbox/batches/<name>.jsonl     Claude -> app   alphas to queue (importer JSONL format; SuperAlpha
                                                   lines carry "type":"SUPER", "selection", "combo")
    inbox/commands/<id>.json       Claude -> app   e.g. {"cmd": "fetch_fields", ...}
    outbox/status.json             app -> Claude   heartbeat: version, queue, sims left, sign-in
    outbox/fields/<key>.tsv        app -> Claude   field lists for role assignment
    outbox/acks/<name>.json        app -> Claude   what happened to each batch / command
    outbox/results/<batch>.txt     app -> Claude   results block once a batch has finished
    outbox/requests/<ts>.md        app -> Claude   improvement requests typed in the app
    outbox/briefs/<ts>.json        app -> Claude   research briefs (region/dataset or 'Claude picks')
    outbox/library/*               app -> Claude   the account's submitted alphas + SuperAlphas (pull_library)

The same repo holds the app's code, which is what the Update button pulls.
Only the Contents API is used, so one fine-grained token with
"Contents: read and write" on that single repo is enough.
"""
from __future__ import annotations

import base64
import io
import json
import shutil
import socket
import threading
import time
import zipfile
from pathlib import Path
from typing import Callable

import requests

from . import __version__, store
from .config import APP_DIR, BASE_SETTINGS, DATA_DIR, REGION_PRESETS, SIGN_FLIP_REGIONS
from .export import to_claude, to_csv
from .importer import parse as parse_import
from .precheck import analyze, analyze_super, sign_flip

GITHUB_API = "https://api.github.com"
KEYRING_GH = "alpha-factory-github"
UPDATE_SKIP = {"inbox", "outbox", "data", ".venv", ".git", "__pycache__", ".pytest_cache"}


# ---------------------------------------------------------------------------
# token storage
# ---------------------------------------------------------------------------
def save_token(repo: str, token: str) -> None:
    import keyring
    keyring.set_password(KEYRING_GH, "repo", repo)
    keyring.set_password(KEYRING_GH, "token", token)


def load_token() -> tuple[str, str] | None:
    try:
        import keyring
        repo = keyring.get_password(KEYRING_GH, "repo")
        tok = keyring.get_password(KEYRING_GH, "token")
        return (repo, tok) if repo and tok else None
    except Exception:  # noqa: BLE001
        return None


def default_repo() -> str:
    p = APP_DIR / "update.json"
    try:
        return json.loads(p.read_text()).get("repo", "")
    except (OSError, ValueError):
        return ""


# ---------------------------------------------------------------------------
# minimal GitHub Contents API client
# ---------------------------------------------------------------------------
class GitHubRepo:
    def __init__(self, repo: str, token: str, branch: str = "main", api: str = GITHUB_API):
        self.repo, self.branch, self.api = repo.strip().strip("/"), branch, api.rstrip("/")
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                               "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "alpha-factory"})

    def _u(self, path: str) -> str:
        return f"{self.api}/repos/{self.repo}/contents/{path.lstrip('/')}"

    def check(self) -> tuple[bool, str]:
        try:
            r = self.s.get(f"{self.api}/repos/{self.repo}", timeout=30)
        except requests.RequestException as e:
            return False, f"Network error: {e}"
        if r.status_code == 200:
            perms = (r.json() or {}).get("permissions") or {}
            if perms and not perms.get("push", True):
                return False, "Token can read but not write. Give it Contents: Read and write."
            return True, "Connected."
        if r.status_code in (401, 403):
            return False, "GitHub refused the token (expired, or no access to this repo)."
        if r.status_code == 404:
            return False, "Repo not found. Check the name, and that the token includes this repo."
        return False, f"HTTP {r.status_code}: {r.text[:200]}"

    def list_dir(self, path: str) -> list[dict]:
        r = self.s.get(self._u(path), params={"ref": self.branch}, timeout=30)
        if r.status_code == 404:
            return []
        r.raise_for_status()
        js = r.json()
        return js if isinstance(js, list) else []

    def get_file(self, path: str) -> tuple[bytes, str] | None:
        r = self.s.get(self._u(path), params={"ref": self.branch}, timeout=30)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        js = r.json()
        if js.get("content") is None and js.get("download_url"):
            raw = self.s.get(js["download_url"], timeout=60)
            raw.raise_for_status()
            return raw.content, js["sha"]
        return base64.b64decode(js.get("content") or ""), js["sha"]

    def put_file(self, path: str, content: str | bytes, message: str) -> None:
        data = content.encode() if isinstance(content, str) else content
        for attempt in range(3):
            existing = self.get_file(path)
            if existing and existing[0] == data:
                return                      # unchanged: no commit
            body = {"message": message, "content": base64.b64encode(data).decode(), "branch": self.branch}
            if existing:
                body["sha"] = existing[1]
            r = self.s.put(self._u(path), json=body, timeout=60)
            if r.status_code in (200, 201):
                return
            if r.status_code in (409, 422) and attempt < 2:   # sha race: re-read and retry
                time.sleep(1.5)
                continue
            raise RuntimeError(f"GitHub write {path} failed: HTTP {r.status_code} {r.text[:200]}")

    def zipball(self) -> bytes:
        r = self.s.get(f"{self.api}/repos/{self.repo}/zipball/{self.branch}", timeout=120, allow_redirects=True)
        r.raise_for_status()
        return r.content


# ---------------------------------------------------------------------------
# sync service
# ---------------------------------------------------------------------------
class SyncService:
    INSTANCE_PORT = 47431   # held while one app process owns syncing

    def __init__(self, get_client: Callable, get_worker: Callable, repo_factory: Callable | None = None,
                 db_path=None, single_instance: bool = False):
        self.get_client, self.get_worker = get_client, get_worker
        self.single_instance = single_instance
        self._guard: socket.socket | None = None
        self.repo_factory = repo_factory or self._default_repo
        self.db = db_path
        self.enabled = bool(store.kv_get("sync_enabled", True, path=db_path))
        self.interval = int(store.kv_get("sync_interval", 60, path=db_path))
        self.auto_run = bool(store.kv_get("sync_auto_run", True, path=db_path))
        self.daily_cap = int(store.kv_get("sync_daily_cap", 300, path=db_path))
        self.message = "Not started."
        self.last_sync = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @staticmethod
    def _default_repo():
        t = load_token()
        return GitHubRepo(*t) if t else None

    def save_settings(self) -> None:
        for k, v in (("sync_enabled", self.enabled), ("sync_interval", self.interval),
                     ("sync_auto_run", self.auto_run), ("sync_daily_cap", self.daily_cap)):
            store.kv_set(k, v, path=self.db)

    # -- thread -----------------------------------------------------------
    def _claim_instance(self) -> bool:
        """Only one running app may sync, or two copies import the same batch and race."""
        if not self.single_instance or self._guard:
            return True
        sk = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sk.bind(("127.0.0.1", self.INSTANCE_PORT))
            sk.listen(1)
        except OSError:
            sk.close()
            return False
        self._guard = sk
        return True

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        if not self._claim_instance():
            self.message = ("Another Alpha Factory window is already running and syncing. "
                            "Close the extra black window(s) so only one copy runs.")
            store.log(self.message, "WARN", path=self.db)
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="alpha-factory-sync", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self.enabled:
                try:
                    self.sync_once()
                except Exception as e:  # noqa: BLE001
                    self.message = f"Sync error: {e}"
                    store.log(self.message, "WARN", path=self.db)
            self._stop.wait(max(15, self.interval))

    # -- one pass ---------------------------------------------------------
    def sync_once(self) -> str:
        with self._lock:
            repo = self.repo_factory()
            if repo is None:
                self.message = "GitHub sync not set up (Connect page)."
                return self.message
            n_cmd = self._pull_commands(repo)
            n_batch = self._pull_batches(repo)
            self._auto_start()
            n_res = self._push_results(repo)
            self._push_status(repo)
            self.last_sync = time.time()
            self.message = (f"Synced {time.strftime('%H:%M:%S')}: {n_batch} batch(es) in, {n_cmd} command(s), "
                            f"{n_res} result file(s) out.")
            return self.message

    def _auto_start(self) -> bool:
        """Self-healing loop: if Claude's alphas sit in the queue and the runner is idle, start it.
        Respects a manual Stop, a biometrics/limit pause and the daily cap."""
        if not self.auto_run or store.kv_get("runner_user_stopped", False, path=self.db):
            return False
        w = self.get_worker()
        reason = getattr(w.state, "paused_reason", "")
        if w.alive():
            return False
        # biometrics / sign-in / daily limit need the user; an unexpected error is retried after 5 minutes
        if reason and not (reason == "error" and time.time() - getattr(w.state, "error_at", 0) > 300):
            return False
        queued = [r for r in store.list_alphas(["QUEUED"], path=self.db) if r.get("source") == "claude"]
        if not queued:
            return False
        today0 = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
        if sims_from_claude_since(today0, self.db) > self.daily_cap:
            return False
        try:
            if not self.get_client().auth_info():
                return False
        except Exception:  # noqa: BLE001
            return False
        w.start()
        store.log(f"Auto-started the runner for {len(queued)} queued alphas from Claude.", path=self.db)
        return True

    def _seen(self) -> dict:
        return store.kv_get("sync_seen", {}, path=self.db) or {}

    def _mark(self, path: str, sha: str) -> None:
        seen = self._seen()
        seen[path] = sha
        store.kv_set("sync_seen", seen, path=self.db)

    # commands ------------------------------------------------------------
    def _pull_commands(self, repo: GitHubRepo) -> int:
        n = 0
        seen = self._seen()
        for item in repo.list_dir("inbox/commands"):
            if item.get("type") != "file" or not item["name"].endswith(".json"):
                continue
            if seen.get(item["path"]) == item["sha"]:
                continue
            got = repo.get_file(item["path"])
            if not got:
                continue
            try:
                cmd = json.loads(got[0].decode())
                ack = self._run_command(repo, cmd)
            except Exception as e:  # noqa: BLE001
                ack = {"ok": False, "error": repr(e)}
            ack.update(file=item["name"], at=time.strftime("%Y-%m-%d %H:%M:%S"))
            repo.put_file(f"outbox/acks/{item['name']}", json.dumps(ack, indent=1), f"ack {item['name']}")
            self._mark(item["path"], item["sha"])
            store.log(f"Command {item['name']}: {'ok' if ack.get('ok') else ack.get('error')}", path=self.db)
            n += 1
        return n

    def _run_command(self, repo: GitHubRepo, cmd: dict) -> dict:
        c = cmd.get("cmd")
        client = self.get_client()
        if c == "fetch_fields":
            region, universe = cmd["region"], cmd.get("universe") or REGION_PRESETS.get(cmd["region"], {}).get("universe")
            delay = int(cmd.get("delay", 1))
            if not client.auth_info():
                return {"ok": False, "error": "BRAIN not signed in on the laptop"}
            fl = client.data_fields(region, universe, delay, dataset_id=cmd.get("dataset_id", ""),
                                    search=cmd.get("search", ""))
            store.upsert_fields(region, universe, delay, fl, path=self.db)
            key = f"{region}_{universe}_D{delay}_{cmd.get('dataset_id') or 'search-' + cmd.get('search', '')}"
            repo.put_file(f"outbox/fields/{key}.tsv", fields_tsv(fl), f"fields {key}")
            return {"ok": True, "fields": len(fl), "path": f"outbox/fields/{key}.tsv",
                    "note": getattr(client, "last_note", "")}
        if c == "start_runner":
            store.kv_set("runner_user_stopped", False, path=self.db)
            return {"ok": True, "started": self._auto_start() or self.get_worker().alive()}
        if c == "push_results":
            rows = store.list_alphas(["DONE", "ERROR"], batch=cmd["batch"], path=self.db)
            repo.put_file(f"outbox/results/{cmd['batch']}.txt", to_claude(sorted(rows, key=lambda r: r["id"]), cmd["batch"]),
                          f"results {cmd['batch']}")
            return {"ok": True, "rows": len(rows)}
        if c == "check":
            if not client.auth_info():
                return {"ok": False, "error": "BRAIN not signed in on the laptop"}
            res = client.check(cmd["alpha_id"], max_wait=600)
            checks = (res.get("is") or {}).get("checks") if isinstance(res, dict) else None
            # BRAIN often answers before the correlation checks finish: ask the correlation endpoints directly
            corr = {}
            for c in checks or []:
                kind = {"SELF_CORRELATION": "self", "PROD_CORRELATION": "prod"}.get(c.get("name"))
                if kind and c.get("result") == "PENDING":
                    cr = client.correlations(cmd["alpha_id"], kind, max_wait=600)
                    mx = cr.get("max") if isinstance(cr, dict) else None
                    corr[kind] = {"max": mx, "error": cr.get("_error") if isinstance(cr, dict) else None,
                                  "top": _corr_rows(cr)[:8]}
                    if isinstance(mx, (int, float)):
                        c.update(value=round(mx, 4), limit=0.7, result="PASS" if mx < 0.7 else "FAIL",
                                 note="from /correlations (Sharpe +10% exception not applied)")
            # BRAIN lets a correlated alpha through if its Sharpe is >= 10% above every alpha it correlates with
            own = _check_value(checks, "LOW_SHARPE")
            top = (corr.get("self") or {}).get("top") or []
            hits = [r for r in top if isinstance(r.get("correlation"), (int, float)) and r["correlation"] >= 0.7]
            if own and hits and all(isinstance(r.get("sharpe"), (int, float)) for r in hits):
                ok = all(own >= 1.1 * r["sharpe"] for r in hits)
                corr["self"]["sharpe_exception"] = ok
                for c in checks or []:
                    if c.get("name") == "SELF_CORRELATION" and c.get("result") == "FAIL" and ok:
                        c.update(result="PASS", note="Sharpe >= 1.1x every self-correlated alpha (from /correlations)")
            row = store.find_by_alpha_id(cmd["alpha_id"], path=self.db)
            if row and checks:
                store.update_alpha(row["id"], checks=checks, path=self.db)
            return {"ok": not res.get("_error"), "checks": checks, "correlations": corr, "error": res.get("_error")}
        if c == "near_passers":
            from . import analysis, nearpass
            rows = store.list_alphas(["DONE"], limit=20000, path=self.db)
            if cmd.get("region"):
                rows = [r for r in rows if (r.get("settings") or {}).get("region") == cmd["region"]]
            items = nearpass.near_passers(rows, float(cmd.get("corr_margin", 0.03)), float(cmd.get("rel_margin", 0.10)),
                                          include_far=bool(cmd.get("include_far")))
            ids = [a["alpha_id"] for a in items]
            corr = analysis.pnl_correlation(ids) if len(ids) > 1 else None
            groups = nearpass.sibling_groups(items, corr)
            best = nearpass.pick_best(items, groups)
            repo.put_file("outbox/nearpass.txt", nearpass.to_text(items, groups, best), "near-passers")
            return {"ok": True, "rows": len(items), "path": "outbox/nearpass.txt"}
        if c == "ready_to_submit":
            # v3.9: the Ready to submit list (all checks pass, not submitted), suggested order, -> outbox/ready.txt
            from . import analysis, nearpass, passed
            rows = store.list_alphas(["DONE"], limit=20000, path=self.db)
            sub = {x["id"] for x in store.get_library(path=self.db) if x.get("id")}
            items = passed.ready(rows, sub)
            ids = [a["alpha_id"] for a in items]
            corr = analysis.pnl_correlation(ids) if len(ids) > 1 else None
            groups = nearpass.sibling_groups(items, corr)
            items = passed.plan(items, groups, nearpass.pick_best(items, groups))
            repo.put_file("outbox/ready.txt", passed.to_text(items), "ready to submit")
            return {"ok": True, "rows": len(items), "path": "outbox/ready.txt"}
        if c == "describe":
            # fill the description fields BRAIN requires before submission (SuperAlphas need 100+ chars for both)
            body = {}
            if cmd.get("name"):
                body["name"] = cmd["name"]
            for part in ("regular", "combo", "selection"):
                if cmd.get(part):
                    body[part] = {"description": cmd[part]}
            r = client.request("PATCH", f"/alphas/{cmd['alpha_id']}", json=body, retries=1, timeout=20)
            return {"ok": r.ok, "status": r.status_code, "reply": r.text[:400]}
        if c == "set_runner":
            w = self.get_worker()
            if "slots" in cmd:
                w.cfg.slots = max(1, min(int(cmd["slots"]), 10))
            if "multi_size" in cmd:
                w.cfg.multi_size = max(1, min(int(cmd["multi_size"]), 10))
            store.kv_set("runner_cfg", {"slots": w.cfg.slots, "multi_size": w.cfg.multi_size}, path=self.db)
            return {"ok": True, "slots": w.cfg.slots, "multi_size": w.cfg.multi_size}
        if c == "set_daily_cap":
            cap = max(10, min(int(cmd["cap"]), 5000))
            self.daily_cap = cap
            store.kv_set("sync_daily_cap", cap, path=self.db)
            return {"ok": True, "daily_cap": cap}
        if c == "account_report":
            if not client.auth_info():
                return {"ok": False, "error": "BRAIN not signed in on the laptop"}
            ops = client.operators()
            if ops:
                from .superalpha import compact_defs
                store.kv_set("operators", sorted({o.get("name") for o in ops if o.get("name")}), path=self.db)
                store.kv_set("operator_defs", compact_defs(ops), path=self.db)
            alphas = client.user_alphas(int(cmd.get("max", 3000)))
            files = account_report(alphas, ops)
            for name, body in files.items():
                repo.put_file(f"outbox/account/{name}", body, f"account {name}")
            return {"ok": True, "alphas": len(alphas), "operators": len(ops), "files": sorted(files),
                    "note": getattr(client, "last_note", "")}
        if c == "super_preview":
            # free: how many alphas a SuperAlpha selection picks, so Claude can fix syntax before a batch
            if not client.auth_info():
                return {"ok": False, "error": "BRAIN not signed in on the laptop"}
            res = client.super_selection(cmd["selection"], cmd.get("region", "GLB"), int(cmd.get("delay", 1)),
                                         int(cmd.get("selectionLimit", cmd.get("selection_limit", 100))),
                                         cmd.get("selectionHandling", cmd.get("selection_handling", "POSITIVE")))
            if res.get("_error"):
                return {"ok": False, "error": res["_error"], "selection": cmd["selection"]}
            return {"ok": True, "selection": cmd["selection"], "count": res.get("count"),
                    "message": res.get("message"), "sample": res.get("sample")}
        if c == "pull_library":
            # every submitted alpha + SuperAlpha (no sims); runs in the background, files land in outbox/library/
            if not client.auth_info():
                return {"ok": False, "error": "BRAIN not signed in on the laptop"}
            from .library import PULL
            types = cmd.get("types") or ["REGULAR", "SUPER"]
            started = PULL.start(client, self.repo_factory, types=types, with_pnl=bool(cmd.get("pnl", True)),
                                 max_n=int(cmd.get("max", 6000)), db=self.db)
            return {"ok": True, "started": started, "note": "running in the background; see outbox/library/summary.md"
                    if started else "a pull is already running"}
        if c == "fetch_feed":
            # announcements, competitions, pyramid multipliers, theme datasets -> outbox/brain/
            if not client.auth_info():
                return {"ok": False, "error": "BRAIN not signed in on the laptop"}
            from . import feed as feedmod
            f = feedmod.fetch(client, delay=int(cmd.get("delay", 1)), limit=int(cmd.get("max", 40)))
            feedmod.save(f, path=self.db)
            repo.put_file("outbox/brain/feed.md", feedmod.to_markdown(f), "brain feed")
            repo.put_file("outbox/brain/feed.json", json.dumps(f, indent=1, default=str)[:900_000], "brain feed json")
            return {"ok": True, "messages": len(f["messages"]), "competitions": len(f["competitions"]),
                    "theme_datasets": len(f["theme_datasets"]), "pp_theme": f["pp_theme"], "errors": f["errors"]}
        if c == "tag_all":
            # add the "Alpha Factory" tag on BRAIN to every alpha this app simulated (merged with existing tags)
            if not client.auth_info():
                return {"ok": False, "error": "BRAIN not signed in on the laptop"}
            from .tagging import BACKFILL
            return {"ok": True, "started": BACKFILL.start(client, db=self.db)}
        if c == "label":
            ids = [r["id"] for r in store.list_alphas(batch=cmd.get("batch") or None, path=self.db)
                   if not cmd.get("tags") or r.get("tag") in cmd["tags"]]
            n = store.edit_labels(ids, add=cmd.get("add", []), remove=cmd.get("remove", []), path=self.db)
            return {"ok": True, "rows": n}
        if c == "cancel_batch":
            rows = store.list_alphas(["QUEUED"], batch=cmd["batch"], path=self.db)
            for r in rows:
                store.update_alpha(r["id"], status="CANCELLED", path=self.db)
            return {"ok": True, "cancelled": len(rows)}
        return {"ok": False, "error": f"unknown cmd {c!r}"}

    # batches -------------------------------------------------------------
    def _pull_batches(self, repo: GitHubRepo) -> int:
        n = 0
        seen = self._seen()
        for item in repo.list_dir("inbox/batches"):
            if item.get("type") != "file" or not item["name"].endswith((".jsonl", ".json", ".txt", ".md")):
                continue
            if seen.get(item["path"]) == item["sha"]:
                continue
            got = repo.get_file(item["path"])
            if not got:
                continue
            batch = item["name"].rsplit(".", 1)[0]
            ack = self.import_batch(got[0].decode(), batch)
            ack.update(file=item["name"], at=time.strftime("%Y-%m-%d %H:%M:%S"))
            repo.put_file(f"outbox/acks/{batch}.json", json.dumps(ack, indent=1), f"ack {batch}")
            self._mark(item["path"], item["sha"])
            n += 1
        return n

    def import_batch(self, text: str, batch: str) -> dict:
        meta, body_lines = {}, []
        for line in text.splitlines():
            s = line.strip()
            if s.startswith("{") and '"_meta"' in s:
                try:
                    meta = json.loads(s)["_meta"]
                    continue
                except ValueError:
                    pass
            body_lines.append(line)
        items = parse_import("\n".join(body_lines))
        defaults = dict(BASE_SETTINGS)
        dflt = meta.get("defaults") or {}
        region = dflt.get("region", "USA")
        p = REGION_PRESETS.get(region, REGION_PRESETS["USA"])
        defaults.update(region=region, universe=p["universe"], delay=1, decay=p["decay"], truncation=p["truncation"],
                        neutralization=p["neutralization"], maxTrade=p["maxTrade"])
        defaults.update(dflt)
        op_cap, field_cap = meta.get("op_cap", 8), meta.get("field_cap", 3)
        twins = meta.get("twins", True)
        labels = store.clean_labels(meta.get("labels") or "")
        batch_kind = str(meta.get("type") or "REGULAR").upper()
        allowed = set(store.kv_get("operators", [], path=self.db) or []) or None
        out = {"ok": True, "batch": batch, "queued": [], "duplicates": [], "rejected": [], "twins": 0}
        for it in items:
            s = dict(defaults)
            s.update(it.settings)
            s["delay"] = int(s.get("delay", 1))
            kind = "SUPER" if (it.kind == "SUPER" or batch_kind == "SUPER") else "REGULAR"
            if kind == "SUPER":
                s.pop("simulationMode", None)          # REGULAR-only setting
                an = analyze_super(it.selection, it.expression, region=s["region"], allowed_ops=allowed)
            else:
                an = analyze(it.expression, field_index=store.field_index(s["region"], path=self.db),
                             allowed_ops=allowed, op_cap=op_cap, field_cap=field_cap)
            tag = it.tag or f"{'S' if kind == 'SUPER' else 'C'}{len(out['queued']) + len(out['rejected']) + 1}"
            if an.errors:
                out["rejected"].append({"tag": tag, "errors": an.errors})
                continue
            rid, new = store.add_alpha(it.expression, s, tag=tag, batch=batch, mechanism=it.mechanism,
                                       rationale=it.rationale, sign_note=it.sign_note, source="claude",
                                       kind=kind, selection=it.selection, labels=labels, path=self.db)
            (out["queued"] if new else out["duplicates"]).append(tag)
            if kind == "SUPER":
                out["supers"] = out.get("supers", 0) + int(new)
            if new and twins and kind == "REGULAR" and s["region"] in SIGN_FLIP_REGIONS:
                _, n2 = store.add_alpha(sign_flip(it.expression), s, tag=f"{tag}-flip", batch=batch,
                                        mechanism=it.mechanism, rationale=f"Sign-flip twin of {tag}",
                                        sign_note=it.sign_note, source="claude", twin_of=rid, path=self.db)
                out["twins"] += n2
            if an.warnings:
                out.setdefault("warnings", []).append({"tag": tag, "warnings": an.warnings})
        n_new = len(out["queued"]) + out["twins"]
        store.log(f"Imported batch {batch} from Claude: {n_new} queued, {len(out['rejected'])} rejected, "
                  f"{len(out['duplicates'])} duplicates.", path=self.db)
        # auto-run within the daily cap
        today0 = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
        used = sims_from_claude_since(today0, self.db)
        if n_new and self.auto_run and meta.get("auto_run", True):
            if used > self.daily_cap:
                out["held"] = f"daily cap reached ({used}/{self.daily_cap}); press Start in the app to run"
            else:
                client = self.get_client()
                if client.auth_info():
                    w = self.get_worker()
                    if not w.alive():
                        w.start()
                    out["running"] = True
                else:
                    out["held"] = "BRAIN not signed in on the laptop; sign in and press Start"
        return out

    # results -------------------------------------------------------------
    def _push_results(self, repo: GitHubRepo) -> int:
        pushed = store.kv_get("sync_pushed", {}, path=self.db) or {}
        n = 0
        for batch in store.list_batches(path=self.db):
            rows = store.list_alphas(batch=batch, path=self.db)
            if not rows or any(r["status"] in ("QUEUED", "RUNNING") for r in rows):
                continue
            sig = f"{len(rows)}:{max(r['updated_at'] or 0 for r in rows):.0f}"
            if pushed.get(batch) == sig:
                continue
            rows = sorted(rows, key=lambda r: r["id"])
            repo.put_file(f"outbox/results/{batch}.txt", to_claude(rows, batch), f"results {batch}")
            repo.put_file(f"outbox/results/{batch}.csv", to_csv(rows), f"results csv {batch}")
            pushed[batch] = sig
            store.kv_set("sync_pushed", pushed, path=self.db)
            n += 1
        return n

    def _push_status(self, repo: GitHubRepo) -> None:
        last = store.kv_get("sync_status_pushed", 0, path=self.db) or 0
        client, w = self.get_client(), self.get_worker()
        try:
            signed = bool(client.auth_info())
        except Exception:  # noqa: BLE001
            signed = False
        st = {"app_version": __version__, "brain_signed_in": signed, "demo_mode": getattr(client, "is_mock", False),
              "queue": store.counts(path=self.db), "ratelimit": store.kv_get("ratelimit", {}, path=self.db),
              "runner": {"alive": w.alive(), "paused": w.state.paused_reason, "message": w.state.message,
                         "in_flight": len(getattr(w, "_flights", []) or []), "max_slots": getattr(w.cfg, "slots", None),
                         "learned_cap": store.kv_get("slot_cap", None, path=self.db)}}
        try:
            from . import updater
            us = updater.settings()
            st["auto_update"] = {"on": us.get("on", True), "latest": us.get("latest"), "error": us.get("error"),
                                 "last_check": us.get("last_check")}
        except Exception:  # noqa: BLE001
            pass
        try:
            from .library import PULL
            st["library"] = {"running": PULL.alive(), "message": PULL.state.get("message")}
        except Exception:  # noqa: BLE001
            pass
        elapsed = time.time() - last
        changed = store.kv_get("sync_status_last", None, path=self.db) != json.loads(json.dumps(st, default=str))
        if not ((changed and elapsed >= 180) or elapsed >= 1800):
            return
        st2 = dict(st, updated=time.strftime("%Y-%m-%d %H:%M:%S %z"))
        repo.put_file("outbox/status.json", json.dumps(st2, indent=1, default=str), "status")
        store.kv_set("sync_status_pushed", time.time(), path=self.db)
        store.kv_set("sync_status_last", json.loads(json.dumps(st, default=str)), path=self.db)

    # requests + updates ----------------------------------------------------
    def send_request(self, text: str) -> str:
        repo = self.repo_factory()
        name = time.strftime("%Y%m%d-%H%M%S")
        body = f"# App improvement request\n\nApp version: {__version__}\nSent: {time.strftime('%Y-%m-%d %H:%M %z')}\n\n{text}\n"
        if repo is None:
            p = DATA_DIR / "requests"
            p.mkdir(exist_ok=True)
            (p / f"{name}.md").write_text(body, encoding="utf-8")
            return "Saved locally (GitHub sync not set up). Paste it to Claude."
        repo.put_file(f"outbox/requests/{name}.md", body, f"request {name}")
        return "Sent. Tell Claude \"check requests\"."

    def send_brief(self, region: str, universe: str, dataset: str, mode: str, notes: str,
                   extra: dict | None = None) -> str:
        repo = self.repo_factory()
        name = time.strftime("%Y%m%d-%H%M%S")
        body = json.dumps(brief_body(region, universe, dataset, mode, notes, extra), indent=1, default=str)
        if repo is None:
            p = DATA_DIR / "briefs"
            p.mkdir(exist_ok=True)
            (p / f"{name}.json").write_text(body, encoding="utf-8")
            return "Saved locally (GitHub sync not set up)."
        repo.put_file(f"outbox/briefs/{name}.json", body, f"brief {name}")
        return "Sent. Claude reads briefs at every check-in."


def _corr_rows(cr) -> list[dict]:
    """Turn a /correlations reply (schema.properties + records) into dicts, highest correlation first."""
    if not isinstance(cr, dict):
        return []
    names = [p.get("name") for p in ((cr.get("schema") or {}).get("properties") or [])]
    rows = [dict(zip(names, rec)) for rec in (cr.get("records") or []) if isinstance(rec, (list, tuple))]
    return sorted(rows, key=lambda r: -(r.get("correlation") if isinstance(r.get("correlation"), (int, float)) else
                                        r.get("max") if isinstance(r.get("max"), (int, float)) else -9))


def _check_value(checks, name):
    for c in checks or []:
        if c.get("name") == name and isinstance(c.get("value"), (int, float)):
            return c["value"]
    return None


def brief_body(region: str, universe: str, dataset: str, mode: str, notes: str, extra: dict | None = None) -> dict:
    """A research brief for Claude. Empty or 'Claude picks' fields mean Claude chooses.
    mode can also be 'superalpha' (build SuperAlphas) or 'improve' (extra['alpha'] holds the alpha to improve)."""
    pick = lambda v: (v or "").strip() if (v or "").strip() and (v or "").strip().lower() != "claude picks" else "CLAUDE_PICKS"
    out = {"region": pick(region), "universe": pick(universe), "dataset": pick(dataset), "mode": pick(mode),
           "notes": (notes or "").strip(), "app_version": __version__, "sent": time.strftime("%Y-%m-%d %H:%M %z")}
    if extra:
        out.update(extra)
    return out


def alpha_brief(row: dict) -> dict:
    """Compact description of one local alpha for an 'improve this' brief."""
    from .gates import all_fails
    m = row.get("metrics") or {}
    out = {"tag": row.get("tag"), "alpha_id": row.get("alpha_id"), "kind": row.get("kind") or "REGULAR",
           "settings": {k: v for k, v in (row.get("settings") or {}).items()
                        if k in ("region", "universe", "delay", "decay", "truncation", "neutralization", "maxTrade",
                                 "selectionHandling", "selectionLimit")},
           "expression": row.get("expression"), "mechanism": row.get("mechanism"), "rationale": row.get("rationale"),
           "metrics": {k: m.get(k) for k in ("sharpe", "fitness", "turnover", "returns", "drawdown", "margin")},
           "two_year_sharpe": row.get("two_year_sharpe"), "fails": all_fails(row), "notes": row.get("notes") or ""}
    if row.get("selection"):
        out["selection"] = row["selection"]
    return out


def fields_tsv(fields: list[dict]) -> str:
    lines = ["id\ttype\tcoverage\talpha_count\tuser_count\tdataset\tdescription"]
    for f in fields:
        lines.append("\t".join(str(x if x is not None else "") for x in (
            f.get("id"), f.get("type"), f.get("coverage"), f.get("alpha_count"), f.get("user_count"),
            f.get("dataset_id"), (f.get("description") or "").replace("\t", " ").replace("\n", " "))))
    return "\n".join(lines) + "\n"


def sims_from_claude_since(ts: float, db=None) -> int:
    with store.connect(db) as con:
        return con.execute("SELECT COUNT(*) FROM alphas WHERE source='claude' AND created_at>=?", (ts,)).fetchone()[0]


# ---------------------------------------------------------------------------
# updater
# ---------------------------------------------------------------------------
def remote_version(repo: GitHubRepo) -> str | None:
    got = repo.get_file("factory/__init__.py")
    if not got:
        return None
    for line in got[0].decode().splitlines():
        if line.startswith("__version__"):
            return line.split("=", 1)[1].strip().strip("\"'")
    return None


LAUNCHERS = {"start.bat", "start.sh"}


def _server_address(cfg_text: str) -> str:
    import re as _re
    m = _re.search(r'(?m)^\s*address\s*=\s*"([^"]*)"', cfg_text)
    return m.group(1) if m else ""


def set_server_address(cfg_text: str, address: str) -> str:
    """Set [server] address in a Streamlit config.toml text (adds it if missing)."""
    import re as _re
    if _re.search(r'(?m)^\s*address\s*=', cfg_text):
        return _re.sub(r'(?m)^(\s*address\s*=\s*)"[^"]*"', lambda m: f'{m.group(1)}"{address}"', cfg_text, count=1)
    if "[server]" in cfg_text:
        return cfg_text.replace("[server]", f'[server]\naddress = "{address}"', 1)
    return cfg_text + f'\n[server]\naddress = "{address}"\n'


def apply_update(repo: GitHubRepo, app_dir: Path = APP_DIR) -> str:
    """Download the repo zipball and copy code files over the app. Data, venv, inbox/outbox are untouched."""
    blob = repo.zipball()
    zf = zipfile.ZipFile(io.BytesIO(blob))
    names = zf.namelist()
    root = names[0].split("/")[0] + "/"
    old_req = (app_dir / "requirements.txt").read_text() if (app_dir / "requirements.txt").exists() else ""
    cfg = app_dir / ".streamlit" / "config.toml"
    old_addr = _server_address(cfg.read_text()) if cfg.exists() else ""
    backup = DATA_DIR / "backup" / time.strftime("%Y%m%d-%H%M%S")
    n = 0
    for name in names:
        if name.endswith("/") or not name.startswith(root):
            continue
        rel = name[len(root):]
        if not rel or rel.split("/")[0] in UPDATE_SKIP:
            continue
        if rel in LAUNCHERS and (app_dir / rel).exists():
            # cmd.exe keeps reading a running .bat by byte offset: replacing it mid-run can make the restart
            # after an update execute garbage. Keep the user's launcher; new installs get the new one.
            continue
        dest = app_dir / rel
        if dest.exists():
            (backup / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, backup / rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(zf.read(name))
        n += 1
    if old_addr and cfg.exists():  # keep phone access on/off across updates
        cfg.write_text(set_server_address(cfg.read_text(), old_addr))
    new_req = (app_dir / "requirements.txt").read_text() if (app_dir / "requirements.txt").exists() else ""
    if new_req != old_req:
        marker = app_dir / ".venv" / "installed.ok"
        if marker.exists():
            marker.unlink()
    return f"Updated {n} files (old copies in {backup})."


def account_report(alphas: list[dict], ops: list[dict]) -> dict[str, str]:
    """Operator usage across the account's alphas, plus a compact alpha list (for Claude)."""
    import re as _re
    from collections import Counter
    names = {o.get("name") for o in ops if o.get("name")}
    cats = {o.get("name"): o.get("category", "") for o in ops}
    used_all, used_sub = Counter(), Counter()
    rows = ["id\tstatus\tregion\tuniverse\tdelay\tneut\tsharpe\tfitness\tturnover\tcreated\tcode"]
    for a in alphas:
        code = ((a.get("regular") or {}).get("code") or "") if isinstance(a.get("regular"), dict) else str(a.get("regular") or "")
        toks = set(_re.findall(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(", code))
        toks = {t for t in toks if not names or t in names}
        submitted = str(a.get("status", "")).upper() in ("ACTIVE", "SUBMITTED", "DECOMMISSIONED")
        for t in toks:
            used_all[t] += 1
            if submitted:
                used_sub[t] += 1
        st, is_ = a.get("settings") or {}, a.get("is") or {}
        rows.append("\t".join(str(x) for x in (a.get("id", ""), a.get("status", ""), st.get("region", ""),
                    st.get("universe", ""), st.get("delay", ""), st.get("neutralization", ""), is_.get("sharpe", ""),
                    is_.get("fitness", ""), is_.get("turnover", ""), str(a.get("dateCreated", ""))[:10],
                    code.replace("\t", " ").replace("\r", "").replace("\n", " ")[:600])))
    allops = sorted(names | set(used_all), key=lambda n: (used_all[n], n))
    usage = ["operator\tcategory\tused_in_alphas\tused_in_submitted"]
    usage += [f"{n}\t{cats.get(n, '')}\t{used_all[n]}\t{used_sub[n]}" for n in allops]
    clean = lambda v: str(v if v is not None else "").replace("\t", " ").replace("\r", " ").replace("\n", " ")
    defs = ["operator\tcategory\tscope\tlevel\tdefinition\tdescription"]
    for o in sorted(ops, key=lambda o: (str(o.get("category", "")), str(o.get("name", "")))):
        sc = o.get("scope", "")
        defs.append("\t".join(clean(x) for x in (o.get("name"), o.get("category"), ",".join(sc) if isinstance(sc, list) else sc,
                                                o.get("level"), o.get("definition"), o.get("description"))))
    return {"operator_usage.tsv": "\n".join(usage) + "\n", "alphas.tsv": "\n".join(rows) + "\n",
            "operators.tsv": "\n".join(defs) + "\n"}
