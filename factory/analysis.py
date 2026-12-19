"""Local portfolio views built from the PnL files the runner saves (no BRAIN calls, no sims).

pnl_correlation: pairwise correlation of daily PnL changes, like BRAIN's self-correlation
(which uses a 4-year window). It is an approximation: BRAIN correlates returns over its own
window and universe, so treat values within ~0.05 of a gate as unknown.
"""
from __future__ import annotations

import pandas as pd

from .worker import load_pnl

SELF_CORR_DAYS = 1008      # ~4 years of trading days, BRAIN's self-correlation window


def daily_pnl(alpha_ids: list[str], loader=load_pnl) -> pd.DataFrame:
    cols = {}
    for aid in alpha_ids:
        recs = loader(aid)
        if not recs:
            continue
        s = pd.Series({r["date"]: float(r["pnl"]) for r in recs if r.get("pnl") is not None}).sort_index()
        cols[aid] = s.diff()
    if not cols:
        return pd.DataFrame()
    return pd.DataFrame(cols)


def pnl_correlation(alpha_ids: list[str], days: int = SELF_CORR_DAYS, loader=load_pnl) -> pd.DataFrame:
    df = daily_pnl(alpha_ids, loader)
    if df.empty or df.shape[1] < 2:
        return pd.DataFrame()
    df = df.tail(days)
    df = df.loc[:, df.std() > 0]
    return df.corr().round(2)


def max_pairs(corr: pd.DataFrame, limit: float = 0.7) -> list[tuple[str, str, float]]:
    """Pairs at or above the limit, highest first."""
    out = []
    cols = list(corr.columns)
    for i, a in enumerate(cols):
        for b in cols[i + 1:]:
            v = corr.loc[a, b]
            if pd.notna(v) and v >= limit:
                out.append((a, b, float(v)))
    return sorted(out, key=lambda x: -x[2])


def equal_weight_sharpe(alpha_ids: list[str], loader=load_pnl) -> float | None:
    """Sharpe of the equal-weight sum of daily PnLs: a rough preview of what combining them buys you."""
    df = daily_pnl(alpha_ids, loader).dropna(how="all").fillna(0.0)
    if df.empty or len(df) < 60:
        return None
    tot = df.sum(axis=1)
    sd = tot.std()
    return round(float(tot.mean() / sd * (252 ** 0.5)), 2) if sd > 0 else None
