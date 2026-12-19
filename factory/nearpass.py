"""Near-passers: alphas that miss submission by a small margin, and how to tune them.

An alpha is a near-passer when every check that blocks it misses its limit by a little:
correlation checks by at most `corr_margin` (absolute, e.g. 0.703 vs 0.70), and Sharpe-type checks (IS ladder,
2Y, sub-universe, regions, fitness) by at most `rel_margin` (relative, e.g. 1.52 vs 1.58 = 3.8% short).
Paperwork fails (descriptions, the daily submission limit) don't count as blockers. Some WARNINGs matter too
(cluster test, Power Pool correlation, pool orthogonality), so they are measured and shown, but don't block.

Siblings: near-passers whose daily PnL moves together (local correlation >= 0.7) are grouped, because once you
submit one, the others will usually fail self-correlation. Each group names the one to submit first.
"""
from __future__ import annotations

import re

import pandas as pd

from .gates import local_gates

MAX_KIND = {"SELF_CORRELATION", "PROD_CORRELATION", "POWER_POOL_CORRELATION", "HIGH_TURNOVER",
            "HT_INVESTABLE_MAX_TRADE_TURNOVER", "HT_INVESTABLE_MAX_POSITION_TURNOVER"}
CORR_KIND = {"SELF_CORRELATION", "PROD_CORRELATION", "POWER_POOL_CORRELATION"}
PAPERWORK = {"REGULAR_SUBMISSION", "SUPER_SUBMISSION", "COMBO_DESCRIPTION_LENGTH", "SELECTION_DESCRIPTION_LENGTH",
             "POWER_POOL_DESCRIPTION_LENGTH", "POWER_POOL_DESCRIPTION_FORMAT", "REGULAR_DESCRIPTION_LENGTH"}
# warnings worth watching: they don't block submission, but they decide classification, pools and payouts
WATCH_WARNINGS = {"CLUSTER_TEST", "POWER_POOL_CORRELATION", "POOL_ORTHOGONAL", "HT_AFTER_COST_SHARPE",
                  "HT_LIQUID_TOP200_SHARPE", "HT_INVESTABLE_MAX_TRADE_SHARPE", "HT_INVESTABLE_MAX_POSITION_SHARPE"}
LABELS = {
    "SELF_CORRELATION": "Self corr", "PROD_CORRELATION": "Prod corr", "POWER_POOL_CORRELATION": "Power Pool corr",
    "IS_LADDER_SHARPE": "IS ladder", "LOW_2Y_SHARPE": "2Y Sharpe", "LOW_SHARPE": "Sharpe", "LOW_FITNESS": "Fitness",
    "LOW_SUB_UNIVERSE_SHARPE": "Sub-universe", "HIGH_TURNOVER": "Turnover", "LOW_TURNOVER": "Turnover",
    "CONCENTRATED_WEIGHT": "Max weight", "LOW_ROBUST_UNIVERSE_SHARPE": "Robust universe",
    "LOW_ROBUST_UNIVERSE_SHARPE.WITH_RATIO": "Robust universe", "LOW_ROBUST_UNIVERSE_RETURNS": "Robust returns",
    "LOW_ASI_JPN_SHARPE": "Japan", "LOW_GLB_AMER_SHARPE": "AMER", "LOW_GLB_EMEA_SHARPE": "EMEA",
    "LOW_GLB_APAC_SHARPE": "APAC", "CLUSTER_TEST": "Cluster", "POOL_ORTHOGONAL": "Pool orthogonal",
}
FIXES = {
    "PROD_CORRELATION": "Small corr gaps sometimes cross with another neutralization or tighter truncation; decay "
                        "rarely helps. Or raise Sharpe 10% above the correlated alpha. If not, it needs a new leg.",
    "SELF_CORRELATION": "Submit only the best sibling. Or raise Sharpe 10% above the correlated alpha of yours.",
    "POWER_POOL_CORRELATION": "Another neutralization or a different second field; PP corr needs < 0.5.",
    "IS_LADDER_SHARPE": "Decay +2 to steady recent years. Turnover under 30% cuts the ladder cutoff by 15%.",
    "LOW_2Y_SHARPE": "Recent years are weak: test a slower version (decay +2/+4) or a different neutralization.",
    "LOW_SHARPE": "Try another neutralization or truncation 0.05; avoid lookback fishing.",
    "LOW_FITNESS": "Lower turnover toward 12.5% (decay +3/+6) or concentrate a little (truncation 0.08).",
    "LOW_SUB_UNIVERSE_SHARPE": "The edge leans on small names: test the next larger universe or Max Trade ON.",
    "HIGH_TURNOVER": "Decay +4/+8, or a ts_decay_linear / hump layer.",
    "CONCENTRATED_WEIGHT": "Truncation 0.05 (or 0.03).",
    "LOW_ROBUST_UNIVERSE_SHARPE": "Max Trade ON, or the next larger universe.",
    "LOW_ROBUST_UNIVERSE_SHARPE.WITH_RATIO": "Max Trade ON, or the next larger universe.",
    "LOW_ROBUST_UNIVERSE_RETURNS": "Max Trade ON, or the next larger universe.",
    "LOW_ASI_JPN_SHARPE": "Japan is weak: country neutralization or a Japan-specific gate.",
    "LOW_GLB_AMER_SHARPE": "One region is weak: decay or neutralization variants; check the leg per region.",
    "LOW_GLB_EMEA_SHARPE": "One region is weak: decay or neutralization variants; check the leg per region.",
    "LOW_GLB_APAC_SHARPE": "One region is weak: decay or neutralization variants; check the leg per region.",
}


def _num(x):
    if isinstance(x, (int, float)) and not isinstance(x, bool):
        return float(x)
    if isinstance(x, str):
        m = re.search(r"-?\d+(?:\.\d+)?", x)
        return float(m.group()) if m else None
    return None


def measure(check: dict, corr_margin: float = 0.03, rel_margin: float = 0.10) -> dict | None:
    """How far a check is from its limit. None when it has no numbers."""
    name = check.get("name", "")
    v, lim = _num(check.get("value")), _num(check.get("limit"))
    if v is None or lim is None or lim == 0:
        return None
    over = name in MAX_KIND
    gap = (v - lim) if over else (lim - v)            # > 0 means on the failing side
    if name in CORR_KIND:
        near = gap <= corr_margin
        rel = gap / max(corr_margin, 1e-9)
    else:
        rel_gap = gap / abs(lim)
        near = rel_gap <= rel_margin
        rel = rel_gap / max(rel_margin, 1e-9)
    return {"name": name, "label": LABELS.get(name, name.replace("_", " ").title()), "value": v, "limit": lim,
            "gap": round(gap, 4), "near": near, "score": max(rel, 0.0), "result": check.get("result")}


def _fmt(m: dict) -> str:
    sign = ">" if m["name"] in MAX_KIND else "<"
    return f"{m['label']} {m['value']:g} {sign} {m['limit']:g}"


def assess(row: dict, corr_margin: float = 0.03, rel_margin: float = 0.10) -> dict:
    checks = row.get("checks") or []
    metrics = row.get("metrics") or {}
    blockers, paperwork, pending, warnings, unknown = [], [], [], [], []
    for c in checks:
        name, res = c.get("name", ""), c.get("result")
        if res in ("FAIL", "ERROR"):
            if name in PAPERWORK:
                paperwork.append(LABELS.get(name, name))
                continue
            m = measure(c, corr_margin, rel_margin)
            (blockers.append(m) if m else unknown.append(LABELS.get(name, name)))
        elif res == "PENDING" and name in CORR_KIND:
            pending.append(LABELS.get(name, name))
        elif res == "WARNING" and name in WATCH_WARNINGS:
            m = measure(c, corr_margin, rel_margin)
            if m and m["gap"] > 0:
                warnings.append(m)
    platform = {c.get("name") for c in checks if c.get("result") in ("FAIL", "ERROR")}
    equiv = {"Sharpe": "LOW_SHARPE", "Fitness": "LOW_FITNESS", "Turnover": "HIGH_TURNOVER"}
    for g in local_gates(metrics, row.get("settings") or {}, row.get("kind")):
        if g["result"] != "FAIL" or equiv.get(g["name"]) in platform:
            continue
        lim = _num(g.get("limit"))
        if g["name"] == "Turnover" or lim is None or g.get("value") is None:
            unknown.append(f"{g['name']} (region rule)")
            continue
        m = measure({"name": g["name"], "value": g["value"], "limit": lim}, corr_margin, rel_margin)
        if m:
            m["label"] = f"{g['name']} (region rule)"
            blockers.append(m)
    corr_known = any(c.get("name") in CORR_KIND and c.get("result") in ("PASS", "FAIL") for c in checks)
    if unknown:
        tier = "Far"
    elif not blockers:
        tier = "Ready" if corr_known and not pending else "Needs check"
    elif all(b["near"] for b in blockers) and len(blockers) <= 2:
        tier = "Near: 1 fix" if len(blockers) == 1 else "Near: 2 fixes"
    else:
        tier = "Far"
    fixes = []
    for b in blockers:
        f = FIXES.get(b["name"])
        if f and f not in fixes:
            fixes.append(f)
    score = sum(b["score"] for b in blockers) + 0.5 * len(unknown) * 10
    return {"id": row.get("id"), "alpha_id": row.get("alpha_id"), "tag": row.get("tag"), "batch": row.get("batch"),
            "region": (row.get("settings") or {}).get("region"), "kind": row.get("kind") or "REGULAR",
            "sharpe": metrics.get("sharpe"), "fitness": metrics.get("fitness"), "turnover": metrics.get("turnover"),
            "tier": tier, "score": round(score, 3), "blockers": blockers, "paperwork": paperwork, "pending": pending,
            "warnings": warnings, "unknown": unknown, "fixes": fixes,
            "blocking": "; ".join(_fmt(b) + ("" if b["near"] else " (far)") for b in blockers + []) +
                        ("; " + ", ".join(unknown) if unknown else ""),
            "watch": "; ".join(_fmt(w) for w in warnings)}


TIER_ORDER = {"Ready": 0, "Near: 1 fix": 1, "Needs check": 2, "Near: 2 fixes": 3, "Far": 9}


def near_passers(rows: list[dict], corr_margin: float = 0.03, rel_margin: float = 0.10,
                 include_far: bool = False) -> list[dict]:
    out = []
    for r in rows:
        if r.get("status") != "DONE" or not r.get("alpha_id") or r.get("submitted"):
            continue
        a = assess(r, corr_margin, rel_margin)
        if a["tier"] == "Far" and not include_far:
            continue
        out.append(a)
    return sorted(out, key=lambda a: (TIER_ORDER.get(a["tier"], 9), a["score"], -(a["sharpe"] or 0)))


def sibling_groups(items: list[dict], corr: pd.DataFrame | None, limit: float = 0.7) -> dict[str, int]:
    """alpha_id -> group number. Alphas whose PnL correlates >= limit share a group (chains included)."""
    ids = [a["alpha_id"] for a in items]
    parent = {i: i for i in ids}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    if corr is not None and not corr.empty:
        cols = [c for c in ids if c in corr.columns]
        for i, a in enumerate(cols):
            for b in cols[i + 1:]:
                v = corr.loc[a, b]
                if pd.notna(v) and v >= limit:
                    parent[find(a)] = find(b)
    roots, out = {}, {}
    for i in ids:
        r = find(i)
        roots.setdefault(r, len(roots) + 1)
        out[i] = roots[r]
    return out


def pick_best(items: list[dict], groups: dict[str, int]) -> set[str]:
    """In each group, the one to submit first: best tier, then highest Sharpe x Fitness."""
    best: dict[int, dict] = {}
    for a in items:
        g = groups.get(a["alpha_id"])
        key = (-TIER_ORDER.get(a["tier"], 9), (a["sharpe"] or 0) * (a["fitness"] or 0))
        if g not in best or key > best[g][0]:
            best[g] = (key, a)
    return {v[1]["alpha_id"] for v in best.values()}


def tune_variants(row: dict, assessment: dict, limit: int = 4) -> list[dict]:
    """A few targeted setting changes for the checks that block this alpha (no expression edits)."""
    s = dict(row.get("settings") or {})
    names = {b["name"] for b in assessment["blockers"]}
    decay = int(s.get("decay") or 0)
    neut = (s.get("neutralization") or "").upper()
    trunc = float(s.get("truncation") or 0.08)
    out: list[dict] = []

    def add(suffix, why, **ch):
        ns = dict(s)
        ns.update(ch)
        if ns == s or any(o["settings"] == ns for o in out):
            return
        out.append({"suffix": suffix, "settings": ns, "why": why})

    alt_neuts = [n for n in ("SUBINDUSTRY", "INDUSTRY", "STATISTICAL", "MARKET", "CROWDING") if n != neut]
    if names & CORR_KIND:
        add(f"n{alt_neuts[0][:4].lower()}", "Different neutralization: shifts which risk the PnL shares",
            neutralization=alt_neuts[0])
        add(f"n{alt_neuts[1][:4].lower()}", "Second neutralization option", neutralization=alt_neuts[1])
        add("tr05", "Tighter truncation: trims shared large positions", truncation=0.05)
    if names & {"IS_LADDER_SHARPE", "LOW_2Y_SHARPE", "LOW_SHARPE", "LOW_GLB_AMER_SHARPE", "LOW_GLB_EMEA_SHARPE",
                "LOW_GLB_APAC_SHARPE", "LOW_ASI_JPN_SHARPE"}:
        add(f"dec{decay + 2}", "Decay +2: steadier, lower turnover (ladder cutoff drops 15% under 30% TO)",
            decay=decay + 2)
        add(f"n{alt_neuts[0][:4].lower()}", "Different neutralization", neutralization=alt_neuts[0])
    if names & {"LOW_FITNESS", "HIGH_TURNOVER", "Turnover"}:
        add(f"dec{decay + 4}", "Decay +4: lower turnover raises fitness", decay=decay + 4)
    if "CONCENTRATED_WEIGHT" in names:
        add("tr05", "Truncation 0.05", truncation=0.05)
        add("tr03", "Truncation 0.03", truncation=0.03)
    if names & {"LOW_SUB_UNIVERSE_SHARPE", "LOW_ROBUST_UNIVERSE_SHARPE", "LOW_ROBUST_UNIVERSE_SHARPE.WITH_RATIO",
                "LOW_ROBUST_UNIVERSE_RETURNS"}:
        add("mton", "Max Trade ON: less reliance on small, hard-to-trade names", maxTrade="ON")
    if not out and trunc > 0.05:
        add("tr05", "Truncation 0.05", truncation=0.05)
    return out[:limit]


def to_text(items: list[dict], groups: dict[str, int], best: set[str]) -> str:
    """Compact block for Claude."""
    lines = ["#NEAR-PASSERS", "tier | group | alpha_id | tag | region | Sh | Fit | blocking | watch"]
    for a in items:
        star = "*" if a["alpha_id"] in best else ""
        lines.append(f"{a['tier']} | G{groups.get(a['alpha_id'], 0)}{star} | {a['alpha_id']} | {a['tag'] or ''} | "
                     f"{a['region'] or ''} | {a['sharpe'] or ''} | {a['fitness'] or ''} | {a['blocking'] or '-'} | "
                     f"{a['watch'] or '-'}")
    lines.append("(* = submit this one first in its group; siblings likely fail self-corr after it)")
    return "\n".join(lines)


def max_corr_vs_pool(item_ids: list[str], pool_ids: list[str], loader=None, days: int = 1008) -> dict[str, tuple]:
    """For each item: (highest local PnL correlation with an already-submitted alpha, that alpha's id)."""
    from .analysis import daily_pnl
    from .worker import load_pnl
    pool_ids = [p for p in pool_ids if p not in set(item_ids)]
    if not item_ids or not pool_ids:
        return {}
    df = daily_pnl(list(item_ids) + pool_ids, loader or load_pnl).tail(days)
    if df.empty:
        return {}
    df = df.loc[:, df.std() > 0]
    items = [i for i in item_ids if i in df.columns]
    pool = [p for p in pool_ids if p in df.columns]
    if not items or not pool:
        return {}
    c = pd.concat([df[items], df[pool]], axis=1).corr().loc[items, pool]
    out = {}
    for i in items:
        row = c.loc[i].dropna()
        if not row.empty:
            out[i] = (round(float(row.max()), 2), row.idxmax())
    return out
