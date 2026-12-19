"""PowerPool generator: many distinct, simple hypotheses on one dataset, within Power Pool limits.

Power Pool rules (BRAIN docs): Sharpe >= 1, at most 8 operators (ts_backfill / group_backfill
don't count), at most 3 non-grouping fields, Power Pool self-correlation < 0.5, and a description
of 100+ characters (Idea / Rationale for data / Rationale for operators).

No field roles needed: every skeleton states its own mechanism and the sign question, so a
beginner can pick a dataset and press one button. Kept free of Streamlit for testing.
"""
from __future__ import annotations

import itertools
import random
from dataclasses import dataclass

PP_OP_CAP = 8
PP_FIELD_CAP = 3
MAX_PER_RUN = 500
LOOKBACKS = (20, 60, 120, 252)


@dataclass(frozen=True)
class Skeleton:
    key: str
    mechanism: str
    n_fields: int
    expr: str            # uses {X} {Y} and {L}
    idea: str
    data: str
    ops: str
    sign: str = ""       # "SIGN?" when direction is genuinely unknown


SKELETONS: list[Skeleton] = [
    Skeleton("own_extreme", "vs-own-history", 1, "rank(ts_rank({X}, {L}))",
             "Stocks whose {x} sits near its own {L}-day high should keep outperforming.",
             "{x} moves slowly, so an unusual reading versus the stock's own past is news the market prices with a lag.",
             "ts_rank compares today with the stock's own history; rank makes the book cross-sectional.", "SIGN?"),
    Skeleton("change_z", "change", 1, "rank(ts_zscore(ts_delta({X}, 20), {L}))",
             "A 20-day change in {x} that is large for this stock signals revision drift.",
             "Changes in {x} carry new information; scaling by the stock's own variability keeps noisy names from dominating.",
             "ts_delta measures the change, ts_zscore scales it by its own {L}-day history, rank spreads the book."),
    Skeleton("accel", "change", 1, "rank(ts_delta(ts_delta({X}, 20), 20))",
             "Acceleration in {x}: the trend in {x} speeding up precedes price moves.",
             "Second differences of {x} catch turning points earlier than levels or simple changes do.",
             "Two ts_delta steps give the change in the change; rank removes scale.", "SIGN?"),
    Skeleton("persistence", "change", 1, "rank(ts_sum(sign(ts_delta({X}, 5)), {L}))",
             "Stocks whose {x} keeps rising week after week are under-priced versus one-off jumps.",
             "Persistent small updates in {x} are often ignored by investors who react to large surprises.",
             "sign(ts_delta) counts up versus down weeks, ts_sum adds them over {L} days, rank spreads the book."),
    Skeleton("smooth_z", "vs-own-history", 1, "rank(ts_decay_linear(ts_zscore({X}, {L}), 10))",
             "A smoothed z-score of {x} against its own history captures slow-moving information with low turnover.",
             "{x} is noisy day to day; smoothing keeps the signal and lowers trading costs.",
             "ts_zscore standardises {x}, ts_decay_linear smooths over 10 days, rank spreads the book."),
    Skeleton("peer_level", "vs-peers", 1, "ts_decay_linear(group_zscore({X}, industry), 10)",
             "{x} high relative to industry peers should outperform those peers.",
             "Comparing within an industry removes sector-wide effects in {x}. Levels can be crowded: check correlation.",
             "group_zscore standardises within industry, ts_decay_linear smooths to cut turnover.", "SIGN?"),
    Skeleton("event", "event-gated", 1, "trade_when(days_from_last_change({X}) == 0, rank(ts_delta({X}, 20)), -1)",
             "Trade only on days {x} updates and hold between updates.",
             "{x} arrives in bursts, so re-positioning only on updates keeps the information and drops noise.",
             "days_from_last_change finds update days, trade_when holds the position otherwise, rank(ts_delta) is the signal."),
    Skeleton("stability", "dispersion/stability", 1, "-rank(ts_std_dev({X}, {L}) / ts_mean(abs({X}), {L}))",
             "Stable {x} relative to its level marks dependable fundamentals that earn a quality premium.",
             "Erratic {x} means uncertain business conditions; investors pay up for stability.",
             "ts_std_dev over ts_mean(abs) is a coefficient of variation; the minus sign buys stable names.", "SIGN?"),
    Skeleton("spread", "within-dataset interaction", 2, "rank(ts_zscore(rank({X}) - rank({Y}), {L}))",
             "The gap between {x} and {y} carries disagreement or term structure neither shows alone.",
             "{x} and {y} come from the same dataset, so their spread isolates the difference between the two views.",
             "rank puts both on one scale, the difference is the spread, ts_zscore compares it with its own history.", "SIGN?"),
    Skeleton("ratio", "vs-own-history", 2, "rank(ts_rank({X} / {Y}, {L}))",
             "{x} per unit of {y} rising versus its own history marks real improvement, not scale.",
             "Dividing by {y} removes size effects, so the signal measures intensity.",
             "The ratio normalises, ts_rank compares with the stock's own {L}-day history, rank spreads the book.", "SIGN?"),
    Skeleton("residual", "residual", 2, "rank(ts_regression(ts_zscore({X}, {L}), ts_zscore({Y}, {L}), {L}, rettype=0))",
             "The part of {x} not explained by {y} is the new information.",
             "{x} and {y} overlap; the shared part is likely priced, the residual is not.",
             "ts_regression (residual output) removes what {y} explains from {x}; ts_zscore puts both on one scale.", "SIGN?"),
    Skeleton("gated", "regime-conditioned", 2, "trade_when(ts_rank({Y}, {L}) > 0.5, rank(ts_rank({X}, {L})), -1)",
             "Trust {x} only when {y} is in the top half of its own history.",
             "{y} acts as an attention or coverage gate: when it is high, {x} is fresher and more reliable.",
             "ts_rank on {y} sets the gate, trade_when holds the position otherwise, rank(ts_rank({x})) is the signal.", "SIGN?"),
    Skeleton("weighted", "within-dataset interaction", 2, "rank(ts_rank({X}, {L})) * (1 - rank({Y}))",
             "{x} is a stronger signal where {y} (uncertainty or crowding) is low.",
             "Weighting by low {y} keeps the same idea but leans on names where it is most reliable.",
             "rank(ts_rank) is the signal, (1 - rank({y})) tilts weight toward low-{y} names.", "SIGN?"),
]
SKELETON_BY_KEY = {s.key: s for s in SKELETONS}


@dataclass
class Hypothesis:
    tag: str
    expression: str
    mechanism: str
    description: str
    sign_note: str
    fields: tuple[str, ...]


def _field_expr(f: dict) -> str:
    fid = f["id"]
    core = f"vec_avg({fid})" if (f.get("type") or "").upper() == "VECTOR" else fid
    return f"ts_backfill({core}, 60)"


def description(sk: Skeleton, x: str, y: str = "", lb: int = 60, theme: str = "") -> str:
    fmt = dict(x=x, y=y, L=lb)
    head = f"[Power Pool{': ' + theme if theme else ''}] "
    return (f"{head}Idea: {sk.idea.format(**fmt)} Rationale for data: {sk.data.format(**fmt)} "
            f"Rationale for operators: {sk.ops.format(**fmt)}")


def generate(fields: list[dict], count: int = 50, *, skeleton_keys: list[str] | None = None,
             lookbacks: tuple[int, ...] = LOOKBACKS, theme: str = "", seed: int = 11,
             both_signs: bool = False) -> list[Hypothesis]:
    """Up to `count` distinct hypotheses, mechanisms interleaved so no single idea dominates the run."""
    count = max(1, min(int(count), MAX_PER_RUN))
    rng = random.Random(seed)
    sks = [SKELETON_BY_KEY[k] for k in (skeleton_keys or [s.key for s in SKELETONS]) if k in SKELETON_BY_KEY]
    fl = [f for f in fields if (f.get("type") or "MATRIX").upper() in ("MATRIX", "VECTOR")]
    if not fl or not sks:
        return []
    pools: dict[str, list[tuple]] = {}
    for sk in sks:
        if sk.n_fields == 1:
            combos = [(f,) for f in fl]
        else:
            combos = [c for c in itertools.permutations(fl, 2)]
        lbs = lookbacks if "{L}" in sk.expr else (0,)
        items = [(c, lb) for c in combos for lb in lbs]
        rng.shuffle(items)
        pools[sk.key] = items
    out: list[Hypothesis] = []
    seen: set[str] = set()
    order = list(sks)
    while len(out) < count and any(pools[s.key] for s in order):
        for sk in order:
            if len(out) >= count:
                break
            while pools[sk.key]:
                combo, lb = pools[sk.key].pop()
                X = _field_expr(combo[0])
                Y = _field_expr(combo[1]) if len(combo) > 1 else ""
                expr = sk.expr.format(X=X, Y=Y, L=lb)
                if expr in seen:
                    continue
                seen.add(expr)
                ids = tuple(f["id"] for f in combo)
                desc = description(sk, ids[0], ids[1] if len(ids) > 1 else "", lb or 60, theme)
                n = len(out) + 1
                out.append(Hypothesis(f"PP{n:03d}-{sk.key}", expr, sk.mechanism, desc, sk.sign, ids))
                if both_signs and sk.sign and len(out) < count:
                    neg = f"-({expr})" if not expr.startswith("-") else expr[1:]
                    if neg not in seen:
                        seen.add(neg)
                        out.append(Hypothesis(f"PP{n:03d}-{sk.key}-neg", neg, sk.mechanism,
                                              desc + " (Opposite sign tested.)", "", ids))
                break
    return out[:count]


def ai_prompt(fields: list[dict], n: int, theme: str, region: str, universe: str) -> str:
    lines = "\n".join(f"{f['id']} | {f.get('type') or ''} | {f.get('coverage') if f.get('coverage') is not None else ''} | "
                      f"{(f.get('description') or '')[:100]}" for f in fields[:150])
    return (f"Write {n} distinct Power Pool alpha hypotheses for WorldQuant BRAIN, {region} {universe}, delay 1.\n"
            f"Power Pool theme: {theme or 'none given'}.\n"
            "Hard limits per alpha: at most 8 operators (ts_backfill does not count), at most 3 fields, all from the "
            "list below, copied exactly. Vector fields must be wrapped in vec_avg(...) first. Every alpha needs a "
            "different economic mechanism or a clearly different field combination; no parameter-only variants.\n"
            "Reply with JSONL only, one object per line with keys: tag, expr, mechanism, rationale. The rationale must be "
            "over 100 characters in the form 'Idea: ... Rationale for data: ... Rationale for operators: ...'.\n\n"
            "Fields (id | type | coverage | description):\n" + lines)
