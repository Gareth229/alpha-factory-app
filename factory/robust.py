"""Research tools (v3.3): robustness pack and performance stats. No Streamlit here, so it can be tested."""
from __future__ import annotations

import re
import time
from collections import defaultdict

from .gates import overall

# Next universe up / down per region, for the "does it survive a different universe" test.
UNIVERSE_LADDER = {
    "USA": ["TOP200", "TOP500", "TOP1000", "TOP2000", "TOP3000"],
    "EUR": ["TOP1200", "TOP2500"],
    "GLB": ["TOPDIV3000", "TOP3000", "MINVOL1M"],
    "ASI": ["TOP500", "MINVOL10M", "MINVOL1M"],
    "CHN": ["TOP2000U"],
    "IND": ["TOP500"],
}


def robustness_variants(expression: str, settings: dict) -> list[dict]:
    """A small pack of sims that tests whether a passing alpha is real or tuned.

    Each item: tag suffix, expression, settings, and what it tests. Kept to about 6 sims.
    """
    s = dict(settings)
    region = s.get("region", "")
    out: list[dict] = []

    def add(suffix: str, what: str, expr: str | None = None, **changes):
        ns = dict(s)
        ns.update(changes)
        out.append({"suffix": suffix, "expression": expr or expression, "settings": ns, "tests": what})

    decay = int(s.get("decay", 4) or 0)
    add("dec0", "No decay: is the edge still there without smoothing?", decay=0)
    add(f"dec{decay + 6}", "More decay: does a slower version keep Sharpe (lower turnover, more capacity)?", decay=decay + 6)
    add("tr05", "Tighter truncation (5%): does it depend on a few large positions?", truncation=0.05)
    neut = (s.get("neutralization") or "").upper()
    alt = "SUBINDUSTRY" if neut in ("INDUSTRY", "SECTOR", "MARKET", "COUNTRY") else "MARKET"
    add(f"n{alt[:4].lower()}", f"{alt} neutralization: does the edge survive a different grouping?", neutralization=alt)
    ladder = UNIVERSE_LADDER.get(region, [])
    uni = s.get("universe")
    if uni in ladder:
        i = ladder.index(uni)
        other = ladder[i - 1] if i > 0 else (ladder[i + 1] if i + 1 < len(ladder) else None)
        if other:
            add(f"u{other.lower()}", f"Universe {other}: does it hold outside the universe it was tuned on?", universe=other)
    lb = _shift_lookbacks(expression)
    if lb and lb != expression:
        add("lb", "Every lookback moved one notch: is the result a lucky parameter?", expr=lb)
    return out


_LB_STEPS = [5, 10, 20, 40, 60, 120, 252, 504]


def _shift_lookbacks(expr: str) -> str:
    """Move every ts_* window (an integer argument >= 5 of a ts_ call, not ts_backfill) one step up."""
    out, stack, i = [], [], 0
    name_re = re.compile(r"([A-Za-z_]\w*)\s*\($")
    while i < len(expr):
        ch = expr[i]
        if ch == "(":
            m = name_re.search(expr[:i + 1])
            stack.append(m.group(1) if m else "")
            out.append(ch)
        elif ch == ")":
            if stack:
                stack.pop()
            out.append(ch)
        elif ch == "," and stack and stack[-1].startswith("ts_") and stack[-1] != "ts_backfill":
            m = re.match(r",(\s*)(\d+)(?=\s*[,)])", expr[i:])
            if m and int(m.group(2)) >= 5:
                n = int(m.group(2))
                nxt = next((x for x in _LB_STEPS if x > n), n)
                out.append(f",{m.group(1)}{nxt}")
                i += m.end()
                continue
            out.append(ch)
        else:
            out.append(ch)
        i += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# performance tracking
# ---------------------------------------------------------------------------
_IDENT_RE = re.compile(r"\b([a-z][a-z0-9]*)_[a-z0-9_]+\b(?!\s*\()")
_NOT_FIELDS = {"ts", "group", "vec", "days", "trade", "last", "rank", "scale", "rettype"}


def dataset_prefix(expression: str) -> str:
    """Best guess of the dataset an expression uses: the most common field-id prefix (the part before the first underscore)."""
    counts: dict[str, int] = defaultdict(int)
    for m in _IDENT_RE.finditer(expression or ""):
        p = m.group(1)
        if p not in _NOT_FIELDS and len(p) >= 2:
            counts[p] += 1
    return max(counts, key=counts.get) if counts else "other"


def performance(rows: list[dict], days: int = 30, now: float | None = None) -> dict:
    """Summary of the last `days` of simulations: per day, per mechanism, per region, per dataset."""
    now = now or time.time()
    cut = now - days * 86400
    recent = [r for r in rows if r.get("status") == "DONE" and (r.get("updated_at") or 0) >= cut]
    per_day: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    groups = {"mechanism": defaultdict(lambda: [0, 0]), "region": defaultdict(lambda: [0, 0]),
              "dataset": defaultdict(lambda: [0, 0])}
    for r in recent:
        ok = overall(r).startswith("PASS")
        d = time.strftime("%Y-%m-%d", time.localtime(r.get("updated_at") or now))
        per_day[d][0] += 1
        per_day[d][1] += ok
        keys = {"mechanism": (r.get("mechanism") or "unlabelled")[:40],
                "region": (r.get("settings") or {}).get("region") or "?",
                "dataset": dataset_prefix(r.get("expression") or "") if r.get("kind") != "SUPER" else "SuperAlpha"}
        for g, k in keys.items():
            groups[g][k][0] += 1
            groups[g][k][1] += ok

    def table(d):
        return sorted(({"name": k, "sims": v[0], "passes": v[1], "pass rate": v[1] / v[0] if v[0] else 0.0}
                       for k, v in d.items()), key=lambda x: (-x["passes"], -x["sims"]))

    n, p = len(recent), sum(1 for r in recent if overall(r).startswith("PASS"))
    return {"sims": n, "passes": p, "pass_rate": p / n if n else 0.0,
            "per_day": [{"day": k, "sims": v[0], "passes": v[1]} for k, v in sorted(per_day.items())],
            **{g: table(d) for g, d in groups.items()}}
