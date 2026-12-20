"""Your BRAIN library: every submitted alpha and SuperAlpha, pulled from BRAIN (no simulations),
flattened, optionally with PnL, and summarised for Claude.

Writes outbox/library/ in the sync repo:
  alphas.tsv       one row per submitted REGULAR alpha (settings, IS stats, PnL behaviour, operators, fields, code)
  superalphas.tsv  one row per submitted SuperAlpha (selection + combo code and stats)
  crowding.tsv     per alpha: highest local PnL correlation with another of your alphas (needs PnL)
  summary.md       what the pool looks like: regions, years, stats, operators, fields, selection variables,
                   how alphas behaved after submission
"""
from __future__ import annotations

import io
import json
import math
import re
import statistics
import threading
import time
from collections import Counter, defaultdict
from typing import Callable

from . import store
from .brain import NeedsBiometrics, NotSignedIn, parse_records
from .config import DATA_DIR, EXPRESSION_KEYWORDS, GROUPING_FIELDS, KNOWN_OPERATORS
from .gates import two_year_sharpe
from .worker import _save_pnl, load_pnl

METRICS = ("sharpe", "fitness", "turnover", "returns", "drawdown", "margin", "longCount", "shortCount")
SETTINGS = ("region", "universe", "delay", "decay", "neutralization", "truncation", "maxTrade", "selectionHandling",
            "selectionLimit")
STRING = re.compile(r"\"[^\"]*\"|'[^']*'")
IDENT = re.compile(r"(?<![\w.])([A-Za-z_][A-Za-z0-9_]*)(\s*\()?")


# ---------------------------------------------------------------------------
# parsing
# ---------------------------------------------------------------------------
def _code(part) -> str:
    if isinstance(part, dict):
        return str(part.get("code") or "")
    return str(part or "")


def code_terms(code: str) -> tuple[list[str], list[str]]:
    """(operators called, other identifiers) in a piece of BRAIN code. Strings and local variables are dropped."""
    text = STRING.sub(" ", code or "")
    local = set(re.findall(r"(?:^|;|\n)\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)", text))
    ops, names = [], []
    for m in IDENT.finditer(text):
        name, call = m.group(1), m.group(2)
        if call:
            ops.append(name)
        elif (name not in local and name not in EXPRESSION_KEYWORDS and name.lower() not in ("true", "false", "nan")
              and not re.fullmatch(r"[eE]\d*", name)):
            nxt = text[m.end():m.end() + 2].lstrip()
            if nxt.startswith("=") and not nxt.startswith("=="):
                continue           # keyword argument such as nlength = 250
            names.append(name)
    return ops, names


def flatten(a: dict) -> dict:
    """One BRAIN alpha object -> a flat row."""
    st = a.get("settings") or {}
    is_ = a.get("is") or {}
    kind = str(a.get("type") or "REGULAR").upper()
    row = {"id": a.get("id"), "type": kind, "status": a.get("status"), "name": a.get("name") or "",
           "date_submitted": str(a.get("dateSubmitted") or "")[:19], "date_created": str(a.get("dateCreated") or "")[:19],
           "tags": ",".join(a.get("tags") or []) if isinstance(a.get("tags"), list) else str(a.get("tags") or "")}
    for k in SETTINGS:
        if k in st:
            row[k] = st[k]
    for k in METRICS:
        if is_.get(k) is not None:
            row[k] = is_[k]
    os_ = a.get("os") or {}
    row["os_keys"] = ",".join(sorted(os_)) if isinstance(os_, dict) else str(type(os_).__name__)
    for k, v in a.items():  # any decommission/OS date BRAIN gives (names unverified)
        if ("decom" in k.lower() or k.lower().startswith("dateos") or "osstart" in k.lower()) and v:
            row[f"x_{k}"] = str(v)[:19]
    if isinstance(os_, dict):
        for k in METRICS:
            if os_.get(k) is not None:
                row[f"os_{k}"] = os_[k]
        for k in ("startDate", "sharpe60", "sharpe125", "sharpe250", "sharpe500", "osISSharpeRatio"):
            if os_.get(k) is not None:
                row[f"os_{k}"] = os_[k]
    row["sim_start"], row["sim_end"] = st.get("startDate"), st.get("endDate")
    checks = is_.get("checks") or []
    row["fails"] = ",".join(c.get("name", "") for c in checks if c.get("result") in ("FAIL", "ERROR"))
    cls = []
    for key in ("classifications", "pyramids", "competitions", "themes"):
        for c in a.get(key) or []:
            if isinstance(c, dict):
                cls.append(str(c.get("name") or c.get("id") or ""))
            elif c:
                cls.append(str(c))
    row["classes"] = "; ".join(x for x in cls if x)
    if kind == "SUPER":
        row["selection"] = _code(a.get("selection"))
        row["combo"] = _code(a.get("combo"))
        s_ops, s_vars = code_terms(row["selection"])
        c_ops, _ = code_terms(row["combo"])
        row["operators"] = ",".join(sorted(set(s_ops + c_ops)))
        row["selection_vars"] = ",".join(sorted(set(s_vars)))
        row["n_ops"] = len(s_ops) + len(c_ops)
    else:
        row["code"] = _code(a.get("regular"))
        ops, names = code_terms(row["code"])
        row["operators"] = ",".join(sorted(set(ops)))
        row["n_ops"] = len(ops)
        row["fields"] = ",".join(sorted({n for n in names if n.lower() not in GROUPING_FIELDS}))
        row["groups"] = ",".join(sorted({n for n in names if n.lower() in GROUPING_FIELDS}))
    return row


# ---------------------------------------------------------------------------
# PnL behaviour
# ---------------------------------------------------------------------------
def _sharpe(diffs: list[float]) -> float | None:
    if len(diffs) < 40:
        return None
    mu = sum(diffs) / len(diffs)
    sd = math.sqrt(sum((x - mu) ** 2 for x in diffs) / max(1, len(diffs) - 1))
    return round(mu / sd * math.sqrt(252), 2) if sd > 0 else None


def pnl_behaviour(pnl: list[dict], date_submitted: str) -> dict:
    recs = [r for r in pnl if r.get("pnl") is not None]
    if len(recs) < 60:
        return {}
    vals = [float(r["pnl"]) for r in recs]
    dates = [str(r.get("date"))[:10] for r in recs]
    d = [b - a for a, b in zip(vals, vals[1:])]
    out = {"pnl_days": len(d), "pnl_last_date": dates[-1], "sharpe_2y": two_year_sharpe(recs),
           "sharpe_1y": _sharpe(d[-252:])}
    sub = (date_submitted or "")[:10]
    if sub:
        after = [x for x, dt in zip(d, dates[1:]) if dt > sub]
        out["days_after_submit"] = len(after)
        out["sharpe_after_submit"] = _sharpe(after)
    peak, dd = -1e18, 0.0
    for v in vals[-504:]:
        peak = max(peak, v)
        dd = max(dd, peak - v)
    tot = abs(vals[-1] - vals[max(0, len(vals) - 505)]) or 1.0
    out["dd_2y_vs_pnl_2y"] = round(dd / tot, 2)
    return out


# ---------------------------------------------------------------------------
# summary for Claude
# ---------------------------------------------------------------------------
def _med(xs):
    xs = [x for x in xs if isinstance(x, (int, float))]
    return round(statistics.median(xs), 2) if xs else None


def summary_md(rows: list[dict], crowd: list[dict] | None = None) -> str:
    reg = [r for r in rows if r["type"] != "SUPER"]
    sup = [r for r in rows if r["type"] == "SUPER"]
    L = [f"# BRAIN library summary ({time.strftime('%Y-%m-%d %H:%M')})", "",
         f"Submitted alphas: {len(reg)} regular, {len(sup)} SuperAlphas.",
         "Status: " + ", ".join(f"{k} {n}" for k, n in Counter(str(r.get("status")) for r in rows).most_common()),
         "Region tables use ACTIVE alphas only; decommissioned ones are counted in their own column.", ""]

    def block(title, items, kind):
        L.append(f"## {title}")
        by = defaultdict(list)
        dead = Counter()
        for r in items:
            key = (r.get("region") or "?", f"D{r.get('delay', '?')}")
            if str(r.get("status") or "ACTIVE").upper() == "DECOMMISSIONED":
                dead[key] += 1
                by.setdefault(key, [])
            else:
                by[key].append(r)
        L.append("| region | delay | n active | decommissioned | med Sharpe | med Fitness | med TO | med 2Y | "
                 "med after-submit Sharpe (n) | after-submit < 0 |")
        L.append("|---|---|---|---|---|---|---|---|---|---|")
        for (rg, dl), rs in sorted(by.items(), key=lambda kv: -len(kv[1])):
            aft = [r.get("sharpe_after_submit") for r in rs if r.get("sharpe_after_submit") is not None]
            neg = sum(1 for x in aft if x < 0)
            L.append(f"| {rg} | {dl} | {len(rs)} | {dead[(rg, dl)]} | {_med([r.get('sharpe') for r in rs])} | "
                     f"{_med([r.get('fitness') for r in rs])} | {_med([r.get('turnover') for r in rs])} | "
                     f"{_med([r.get('sharpe_2y') for r in rs])} | {_med(aft)} ({len(aft)}) | {neg} |")
        years = Counter((r.get("date_submitted") or "????")[:4] for r in items)
        L.append("")
        L.append("Submitted per year: " + ", ".join(f"{y}: {n}" for y, n in sorted(years.items())))
        univ = Counter(f"{r.get('region')}/{r.get('universe')}" for r in items)
        L.append("Top universes: " + ", ".join(f"{k} {n}" for k, n in univ.most_common(10)))
        neut = Counter(str(r.get("neutralization")) for r in items)
        L.append("Neutralizations: " + ", ".join(f"{k} {n}" for k, n in neut.most_common(8)))
        L.append("")

    block("Regular alphas by region", reg, "REGULAR")
    ops = Counter(o for r in reg for o in (r.get("operators") or "").split(",") if o)
    L.append("Operators in submitted alphas (alphas using each): " + ", ".join(f"{k} {n}" for k, n in ops.most_common(40)))
    rare = sorted(o for o in KNOWN_OPERATORS if o not in ops)
    L.append("Known operators never used in a submitted alpha: " + ", ".join(rare[:60]))
    fields = Counter(f for r in reg for f in (r.get("fields") or "").split(",") if f)
    L.append("Most used fields: " + ", ".join(f"{k} {n}" for k, n in fields.most_common(40)))
    prefixes = Counter(f.split("_")[0] for f in fields.elements() if "_" in f)
    L.append("Field prefixes (rough dataset proxy): " + ", ".join(f"{k} {n}" for k, n in prefixes.most_common(25)))
    classes = Counter(c.strip() for r in reg for c in (r.get("classes") or "").split(";") if c.strip())
    if classes:
        L.append("Classifications: " + ", ".join(f"{k} {n}" for k, n in classes.most_common(20)))
    L.append("")
    if sup:
        block("SuperAlphas by region", sup, "SUPER")
        sv = Counter(v for r in sup for v in (r.get("selection_vars") or "").split(",") if v)
        L.append("Selection variables you have used (these names work): " + ", ".join(f"{k} {n}" for k, n in sv.most_common(40)))
        combos = Counter(re.sub(r"\s+", " ", r.get("combo") or "").strip() for r in sup)
        L.append("Most used combos:")
        L += [f"- ({n}) `{c[:200]}`" for c, n in combos.most_common(8)]
        best = sorted(sup, key=lambda r: -(r.get("sharpe") or -9))[:5]
        L.append("Best SuperAlphas by IS Sharpe:")
        L += [f"- {r['id']} {r.get('region')} Sh {r.get('sharpe')} Fit {r.get('fitness')} TO {r.get('turnover')}: "
              f"selection `{(r.get('selection') or '')[:160]}` combo `{(r.get('combo') or '')[:120]}`" for r in best]
        L.append("")
    have = [r for r in reg if r.get("sharpe_after_submit") is not None and r.get("sharpe") is not None]
    if have:
        decay = [r["sharpe_after_submit"] - r["sharpe"] for r in have]
        L.append("## After submission")
        L.append(f"{len(have)} regular alphas have PnL after their submission date. Median change vs IS Sharpe: "
                 f"{_med(decay)}. Below zero after submission: {sum(1 for r in have if r['sharpe_after_submit'] < 0)}.")
        L.append("")
    if crowd:
        hi = [c for c in crowd if (c.get("max_corr") or 0) >= 0.7]
        L.append("## Crowding inside your own pool (local PnL correlation, last ~4 years)")
        L.append(f"{len(hi)} of {len(crowd)} alphas have a twin at >= 0.7. Median max correlation: "
                 f"{_med([c.get('max_corr') for c in crowd])}.")
    return _join(L)


def _join(lines: list[str]) -> str:
    """Markdown: tables and bullet lists stay tight, everything else gets its own paragraph."""
    out, prev = [], ""
    for ln in lines:
        tight = ln.startswith(("|", "- ")) and prev.startswith(("|", "- ")) or (
            ln.startswith("- ") and prev.endswith(":"))
        if out and not tight and ln and prev:
            out.append("")
        out.append(ln)
        prev = ln
    return "\n".join(out) + "\n"


def to_tsv(rows: list[dict], cols: list[str]) -> str:
    clean = lambda v: "" if v is None else str(v).replace("\t", " ").replace("\r", " ").replace("\n", " ")
    out = io.StringIO()
    out.write("\t".join(cols) + "\n")
    for r in rows:
        out.write("\t".join(clean(r.get(c)) for c in cols) + "\n")
    return out.getvalue()


REG_COLS = ["id", "status", "date_submitted", "region", "universe", "delay", "decay", "neutralization", "truncation",
            "maxTrade", "sharpe", "fitness", "turnover", "returns", "drawdown", "margin", "sharpe_2y", "sharpe_1y",
            "sharpe_after_submit", "days_after_submit", "max_corr", "n_ops", "operators", "fields", "groups", "classes",
            "name", "tags", "code", "os_sharpe", "os_fitness", "os_turnover", "os_returns", "os_drawdown", "os_keys",
            "os_startDate", "os_sharpe250", "os_sharpe500", "os_osISSharpeRatio", "sim_start", "sim_end",
            "pnl_days", "pnl_last_date"]
SUP_COLS = ["id", "status", "date_submitted", "region", "universe", "delay", "decay", "neutralization", "truncation",
            "maxTrade", "selectionHandling", "selectionLimit", "sharpe", "fitness", "turnover", "returns", "drawdown",
            "margin", "sharpe_2y", "sharpe_1y", "sharpe_after_submit", "max_corr", "selection_vars", "operators",
            "name", "tags", "selection", "combo"]


def crowding(rows: list[dict], loader=load_pnl) -> list[dict]:
    from .analysis import pnl_correlation
    ids = [r["id"] for r in rows if r.get("pnl_days")]
    if len(ids) < 2:
        return []
    corr = pnl_correlation(ids, loader=loader)
    if corr.empty:
        return []
    import numpy as np
    m = corr.to_numpy(copy=True)
    np.fill_diagonal(m, np.nan)
    cols = list(corr.columns)
    out = []
    for i, aid in enumerate(cols):
        row = m[i]
        if np.all(np.isnan(row)):
            continue
        j = int(np.nanargmax(row))
        out.append({"id": aid, "max_corr": round(float(row[j]), 2), "twin": cols[j],
                    "n_above_0_5": int(np.nansum(row >= 0.5)), "n_above_0_7": int(np.nansum(row >= 0.7))})
    return sorted(out, key=lambda x: -x["max_corr"])


# ---------------------------------------------------------------------------
# the pull itself (background thread; the UI and the sync command share it)
# ---------------------------------------------------------------------------
class LibraryPull:
    def __init__(self):
        self.state = {"running": False, "message": "Not pulled yet.", "done": 0, "total": 0, "finished_at": 0}
        self._thread: threading.Thread | None = None

    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self, client, repo_factory: Callable | None = None, types=("REGULAR", "SUPER"), with_pnl: bool = True,
              max_n: int = 6000, db=None) -> bool:
        if self.alive():
            return False
        self._thread = threading.Thread(target=self.run, args=(client, repo_factory, types, with_pnl, max_n, db),
                                        name="alpha-factory-library", daemon=True)
        self._thread.start()
        return True

    def _wait_for_signin(self, client, i: int, n: int, max_wait: float = 6 * 3600) -> None:
        """BRAIN sessions end after ~4 h and need the face check. Pause instead of skipping PnL."""
        t0 = time.time()
        while time.time() - t0 < max_wait:
            self.state["message"] = (f"Paused at {i + 1}/{n}: BRAIN sign-in expired. Do the face check on Connect; "
                                     "the pull carries on by itself.")
            self.state["paused"] = True
            try:
                if client.auth_info():
                    break
            except Exception:  # noqa: BLE001
                pass
            time.sleep(20)
        self.state["paused"] = False

    def run(self, client, repo_factory=None, types=("REGULAR", "SUPER"), with_pnl=True, max_n=6000, db=None) -> dict:
        self.state.update(running=True, done=0, total=0, message="Reading your submitted alphas from BRAIN...")
        try:
            raw = []
            for t in types:
                def prog(n, total, t=t):
                    self.state.update(done=n, total=total, message=f"Reading submitted {t.lower()} alphas: {n}/{total or '?'}")
                raw += client.library_alphas("OS", t, max_n=max_n, on_progress=prog)
            note = getattr(client, "last_note", "")
            rows = [flatten(a) for a in raw if a.get("id")]
            if with_pnl:
                for i, r in enumerate(rows):
                    self.state.update(done=i, total=len(rows), message=f"PnL {i + 1}/{len(rows)} (cached ones are skipped)")
                    pnl = load_pnl(r["id"])
                    for _try in range(3):
                        if pnl:
                            break
                        try:
                            pnl = parse_records(client.recordset(r["id"], "pnl", max_wait=60))
                            if pnl:
                                _save_pnl(r["id"], pnl)
                                pnl = load_pnl(r["id"])
                            break
                        except (NeedsBiometrics, NotSignedIn):
                            self._wait_for_signin(client, i, len(rows))
                        except Exception:  # noqa: BLE001
                            pnl = []
                            break
                    r.update(pnl_behaviour(pnl, r.get("date_submitted", "")))
            crowd = crowding(rows) if with_pnl else []
            mx = {c["id"]: c for c in crowd}
            for r in rows:
                if r["id"] in mx:
                    r["max_corr"] = mx[r["id"]]["max_corr"]
                    r["corr_twin"] = mx[r["id"]]["twin"]
            store.upsert_library(rows, path=db)
            extra = sorted({k for r in rows for k in r if k.startswith("x_")})
            sample = next((a for a in raw if a.get("id") and a.get("status") == "DECOMMISSIONED"), None) or \
                next((a for a in raw if a.get("id")), {})
            files = {"alphas.tsv": to_tsv([r for r in rows if r["type"] != "SUPER"], REG_COLS + extra),
                     "sample_alpha.json": json.dumps({k: v for k, v in sample.items() if k not in ("regular",)},
                                                     indent=1, default=str)[:20000],
                     "superalphas.tsv": to_tsv([r for r in rows if r["type"] == "SUPER"], SUP_COLS + ["os_sharpe", "os_keys"] + extra),
                     "summary.md": summary_md(rows, crowd)}
            if crowd:
                files["crowding.tsv"] = to_tsv(crowd, ["id", "max_corr", "twin", "n_above_0_5", "n_above_0_7"])
            local = DATA_DIR / "library"
            local.mkdir(exist_ok=True)
            for name, body in files.items():
                (local / name).write_text(body, encoding="utf-8")
            pushed = False
            repo = repo_factory() if repo_factory else None
            if repo is not None:
                for name, body in files.items():
                    repo.put_file(f"outbox/library/{name}", body, f"library {name}")
                pushed = True
            n_reg = sum(1 for r in rows if r["type"] != "SUPER")
            msg = (f"Pulled {n_reg} alphas and {len(rows) - n_reg} SuperAlphas"
                   + (f", PnL for {sum(1 for r in rows if r.get('pnl_days'))}" if with_pnl else "")
                   + (". Sent to Claude." if pushed else ".") + (f" {note}" if note else ""))
            self.state.update(running=False, message=msg, finished_at=time.time(), done=len(rows), total=len(rows))
            store.kv_set("library_state", self.state, path=db)
            store.log(msg, path=db)
            return {"ok": True, "regular": n_reg, "super": len(rows) - n_reg, "files": sorted(files), "note": note}
        except Exception as e:  # noqa: BLE001
            self.state.update(running=False, message=f"Library pull failed: {e}")
            store.log(self.state["message"], "WARN", path=db)
            return {"ok": False, "error": repr(e)}


PULL = LibraryPull()


def my_super_templates(limit: int = 15, db=None) -> list[dict]:
    """Your own submitted SuperAlphas, best IS Sharpe first, as starting points on the SuperAlpha page."""
    sup = [r for r in store.get_library("SUPER", path=db) if r.get("selection") and r.get("combo")]
    sup.sort(key=lambda r: -(r.get("sharpe") or -9))
    return sup[:limit]
