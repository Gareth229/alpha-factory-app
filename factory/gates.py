"""Gate evaluation and derived numbers.

The platform's own checks (alpha['is']['checks']) are authoritative. Local gates
add region rules the API doesn't report the way the user's region sheet states
them (CHN returns, TWN margin, KOR/HKG turnover) and an approximate 2Y Sharpe.
"""
from __future__ import annotations

import math

from .config import GATES_D0, GATES_D1, REGION_EXTRA_GATES, SUPER_TO_RANGE


def two_year_sharpe(pnl_records: list[dict]) -> float | None:
    """Approx. last-2-year Sharpe from cumulative PnL records (date, pnl)."""
    vals = [r.get("pnl") for r in pnl_records if r.get("pnl") is not None]
    if len(vals) < 300:
        return None
    vals = vals[-505:]
    d = [b - a for a, b in zip(vals, vals[1:])]
    n = len(d)
    mu = sum(d) / n
    sd = math.sqrt(sum((x - mu) ** 2 for x in d) / max(1, n - 1))
    return round(mu / sd * math.sqrt(252), 2) if sd > 0 else None


def live_stats(pnl_records: list[dict]) -> dict | None:
    """When the alpha actually starts trading (first PnL change) and its Sharpe over that live span.
    A flat start means the data did not exist yet; the headline Sharpe then rests on fewer years."""
    recs = [r for r in pnl_records if r.get("pnl") is not None]
    if len(recs) < 30:
        return None
    vals = [float(r["pnl"]) for r in recs]
    start = next((i for i in range(1, len(vals)) if abs(vals[i] - vals[i - 1]) > 1e-9), None)
    if start is None:
        return None
    d = [b - a for a, b in zip(vals[start - 1:], vals[start:])]
    n = len(d)
    mu = sum(d) / n
    sd = math.sqrt(sum((x - mu) ** 2 for x in d) / max(1, n - 1))
    return {"from": str(recs[start - 1].get("date"))[:7], "years": round(n / 252, 1),
            "sharpe": round(mu / sd * math.sqrt(252), 2) if sd > 0 else None,
            "flat_years": round((start - 1) / 252, 1)}


def local_gates(metrics: dict, settings: dict, kind: str | None = "REGULAR") -> list[dict]:
    if not metrics:
        return []
    delay = int(settings.get("delay", 1))
    region = settings.get("region", "")
    g = dict(GATES_D1 if delay == 1 else GATES_D0)
    g.update(REGION_EXTRA_GATES.get(region, {}).get(delay, {}))
    if (kind or "").upper() == "SUPER":       # same gates except turnover: 2% <= TO < 40%
        g["to_min"], g["to_max"] = SUPER_TO_RANGE
    sh, fit = metrics.get("sharpe"), metrics.get("fitness")
    to, ret, margin = metrics.get("turnover"), metrics.get("returns"), metrics.get("margin")
    out = []

    def add(name, value, ok, limit):
        out.append(dict(name=name, value=value, limit=limit,
                        result="NA" if value is None else ("PASS" if ok else "FAIL")))

    add("Sharpe", sh, sh is not None and sh >= g["sharpe"], f">= {g['sharpe']}")
    add("Fitness", fit, fit is not None and fit >= g.get("fitness", 1.0), f">= {g.get('fitness', 1.0)}")
    add("Turnover", to, to is not None and g["to_min"] <= to <= g["to_max"],
        f"{g['to_min']:.0%}-{g['to_max']:.0%}")
    if "returns" in g:
        add("Returns", ret, ret is not None and ret >= g["returns"], f">= {g['returns']:.0%}")
    if "margin_bps" in g:
        bps = None if margin is None else margin * 1e4
        add("Margin bps", bps, bps is not None and bps >= g["margin_bps"], f">= {g['margin_bps']}")
    return out


def platform_fails(checks: list[dict] | None) -> list[str]:
    return [c.get("name", "?") for c in (checks or []) if c.get("result") in ("FAIL", "ERROR")]


PLATFORM_EQUIV = {"Sharpe": {"LOW_SHARPE"}, "Fitness": {"LOW_FITNESS"},
                  "Turnover": {"LOW_TURNOVER", "HIGH_TURNOVER"}}


def all_fails(row: dict) -> list[str]:
    """Platform fails plus local region rules that the platform didn't already flag."""
    pf = platform_fails(row.get("checks"))
    out = list(pf)
    for g in local_gates(row.get("metrics") or {}, row.get("settings") or {}, row.get("kind")):
        if g["result"] != "FAIL":
            continue
        if PLATFORM_EQUIV.get(g["name"], set()) & set(pf):
            continue
        out.append(f"{g['name']} {g['limit']} (region rule)")
    return sorted(set(out))


def overall(row: dict) -> str:
    """PASS / FAIL / WARN / '' for table colouring."""
    if row.get("status") != "DONE":
        return ""
    if all_fails(row):
        return "FAIL"
    if any(c.get("result") in ("PENDING", "WARNING") for c in row.get("checks") or []):
        return "PASS*"
    return "PASS"
