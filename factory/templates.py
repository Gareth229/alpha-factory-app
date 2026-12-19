"""Hypothesis library: field roles x mechanism templates -> candidate alphas.

The economic sense lives in the ROLE you give each field (what it means, which
direction is good). Templates only turn a role into a testable expression with
one stated mechanism. Start narrow: one lookback, one neutralization, 10-50 sims.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Callable

ROLES = {
    "skip": "Not used.",
    "signal+": "Higher value should mean higher future return (e.g. upward revisions, quality, sentiment).",
    "signal-": "Higher value should mean LOWER future return (e.g. downgrades, leverage, short interest).",
    "signal?": "Direction unclear. Alphas get a SIGN? flag; check the sign-flip result.",
    "scale": "Denominator to remove size (assets, sales, market value of the same currency).",
    "pair": "Second leg compared with a signal field of the same meaning (FY2 vs FY1, actual vs estimate, up vs down).",
    "gate": "Event or regime field: when it updates or is high, the signal is trusted (coverage count, news volume).",
    "risk": "Uncertainty proxy: estimate dispersion, model error, volatility of the metric.",
}


@dataclass
class FieldSpec:
    id: str
    role: str = "skip"
    type: str = "MATRIX"
    coverage: float | None = None


@dataclass
class Ctx:
    group: str
    lookback: int = 252
    short_lookback: int = 20
    backfill: int = 60


@dataclass
class Candidate:
    template: str
    mechanism: str
    expression: str
    rationale: str
    sign_note: str = ""
    fields: list[str] = field(default_factory=list)


def prep(f: FieldSpec, ctx: Ctx) -> str:
    """Backfill (and vec_avg for VECTOR fields). ts_backfill doesn't count toward operator caps."""
    core = f"vec_avg({f.id})" if f.type.upper() == "VECTOR" else f.id
    return f"ts_backfill({core}, {ctx.backfill})"


def raw(f: FieldSpec) -> str:
    return f"vec_avg({f.id})" if f.type.upper() == "VECTOR" else f.id


def _signed(expr: str, f: FieldSpec) -> tuple[str, str]:
    if f.role == "signal-":
        return f"-{expr}", ""
    if f.role == "signal?":
        return expr, "SIGN?"
    return expr, ""


@dataclass
class Template:
    key: str
    name: str
    mechanism: str
    needs: tuple[str, ...]          # roles consumed: ("signal",) or ("signal", "pair") ...
    blurb: str                      # shown in UI
    build: Callable[..., list[Candidate]]
    default_on: bool = True


# ---------------------------------------------------------------------------
# builders
# ---------------------------------------------------------------------------
def _own_history(s: FieldSpec, ctx: Ctx) -> list[Candidate]:
    e, sn = _signed(f"group_rank(ts_rank({prep(s, ctx)}, {ctx.lookback}), {ctx.group})", s)
    return [Candidate("own_history", "vs-own-history", e,
                      f"{s.id} near its own {ctx.lookback}-day extreme means the underlying is moving away from its norm; slow data is priced with a lag.",
                      sn, [s.id])]


def _change(s: FieldSpec, ctx: Ctx) -> list[Candidate]:
    e, sn = _signed(
        f"group_rank(ts_zscore(ts_delta({prep(s, ctx)}, {ctx.short_lookback}), {ctx.lookback}), {ctx.group})", s)
    return [Candidate("change", "change", e,
                      f"A {ctx.short_lookback}-day change in {s.id} that is large relative to its own history is news the market under-reacts to (revision drift).",
                      sn, [s.id])]


def _peers(s: FieldSpec, ctx: Ctx) -> list[Candidate]:
    e, sn = _signed(f"ts_decay_linear(group_zscore({prep(s, ctx)}, {ctx.group}), {ctx.short_lookback})", s)
    return [Candidate("peers", "vs-peers", e,
                      f"{s.id} relative to industry peers, smoothed because a level edge is slow. Level signals are often crowded: check prod correlation first.",
                      (sn + " common factor?").strip(), [s.id])]


def _ratio(s: FieldSpec, sc: FieldSpec, ctx: Ctx) -> list[Candidate]:
    e, sn = _signed(
        f"group_rank(ts_rank({prep(s, ctx)} / {prep(sc, ctx)}, {ctx.lookback}), {ctx.group})", s)
    return [Candidate("ratio", "vs-own-history", e,
                      f"{s.id} per unit of {sc.id} removes size; rising intensity vs its own history marks real improvement, not growth in scale.",
                      sn, [s.id, sc.id])]


def _spread(a: FieldSpec, b: FieldSpec, ctx: Ctx) -> list[Candidate]:
    e, sn = _signed(
        f"group_rank(ts_zscore(rank({prep(a, ctx)}) - rank({prep(b, ctx)}), {ctx.lookback}), {ctx.group})", a)
    return [Candidate("spread", "within-dataset interaction", e,
                      f"The gap between {a.id} and {b.id} (horizon, actual vs estimate, up vs down) carries disagreement or term structure that neither field shows alone.",
                      sn or "SIGN?", [a.id, b.id])]


def _residual(a: FieldSpec, b: FieldSpec, ctx: Ctx) -> list[Candidate]:
    e, sn = _signed(
        f"group_rank(ts_regression(ts_zscore({prep(a, ctx)}, {ctx.lookback}), ts_zscore({prep(b, ctx)}, {ctx.lookback}), {ctx.lookback}, rettype=0), {ctx.group})", a)
    return [Candidate("residual", "residual", e,
                      f"The part of {a.id} not explained by {b.id} over {ctx.lookback} days is the new information; the shared part is likely already priced.",
                      sn, [a.id, b.id])]


def _stability(s: FieldSpec, ctx: Ctx) -> list[Candidate]:
    x = prep(s, ctx)
    e = f"-group_rank(ts_std_dev({x}, {ctx.lookback}) / ts_mean(abs({x}), {ctx.lookback}), {ctx.group})"
    return [Candidate("stability", "dispersion/stability", e,
                      f"Unstable {s.id} (high variation vs its own level) means uncertain fundamentals; stable names earn a quality premium.",
                      "SIGN?", [s.id])]


def _event(s: FieldSpec, ctx: Ctx) -> list[Candidate]:
    inner, sn = _signed(f"group_rank(ts_delta({prep(s, ctx)}, {ctx.short_lookback}), {ctx.group})", s)
    e = f"trade_when(days_from_last_change({raw(s)}) == 0, {inner}, -1)"
    return [Candidate("event", "event-gated", e,
                      f"Re-position only on days {s.id} actually updates and hold in between: the information arrives in bursts, so this cuts turnover and noise.",
                      sn, [s.id])]


def _gated(s: FieldSpec, g: FieldSpec, ctx: Ctx) -> list[Candidate]:
    inner, sn = _signed(f"group_rank(ts_rank({prep(s, ctx)}, {ctx.lookback}), {ctx.group})", s)
    e = f"trade_when(ts_rank({prep(g, ctx)}, {ctx.lookback}) > 0.5, {inner}, -1)"
    return [Candidate("gated", "regime-conditioned", e,
                      f"Trust {s.id} only when {g.id} is in the upper half of its own history (more attention or coverage), where information is fresher.",
                      sn, [s.id, g.id])]


def _low_uncertainty(s: FieldSpec, r: FieldSpec, ctx: Ctx) -> list[Candidate]:
    inner, sn = _signed(f"group_rank(ts_rank({prep(s, ctx)}, {ctx.lookback}), {ctx.group})", s)
    e = f"{inner} * (1 - rank({prep(r, ctx)}))"
    return [Candidate("low_uncertainty", "within-dataset interaction", e,
                      f"The same {s.id} signal is more reliable where {r.id} (uncertainty) is low, so weight it by low uncertainty.",
                      sn, [s.id, r.id])]


def _risk_alone(r: FieldSpec, ctx: Ctx) -> list[Candidate]:
    e = f"-group_rank(ts_zscore({prep(r, ctx)}, {ctx.lookback}), {ctx.group})"
    return [Candidate("risk_alone", "change", e,
                      f"Rising {r.id} vs its own history (more disagreement or error) precedes underperformance as uncertainty is priced.",
                      "SIGN?", [r.id])]


TEMPLATES: list[Template] = [
    Template("own_history", "Own-history extreme", "vs-own-history", ("signal",),
             "group_rank(ts_rank(X, L), group). Is X unusually high for this stock?", _own_history),
    Template("change", "Change vs its own volatility", "change", ("signal",),
             "group_rank(ts_zscore(ts_delta(X, short), L), group). Is X improving fast?", _change),
    Template("event", "Update-gated change", "event-gated", ("signal",),
             "trade_when(days_from_last_change(X)==0, change, -1). Trade only when X updates.", _event),
    Template("stability", "Stability of the metric", "dispersion/stability", ("signal",),
             "-group_rank(ts_std_dev(X,L)/ts_mean(abs(X),L), group). Is X stable?", _stability, False),
    Template("peers", "Peer-relative level (smoothed)", "vs-peers", ("signal",),
             "ts_decay_linear(group_zscore(X, group), short). Often crowded.", _peers, False),
    Template("ratio", "Ratio to a scale field", "vs-own-history", ("signal", "scale"),
             "group_rank(ts_rank(X / S, L), group). Intensity, not size.", _ratio),
    Template("spread", "Spread between two related fields", "within-dataset interaction", ("signal", "pair"),
             "group_rank(ts_zscore(rank(A) - rank(B), L), group).", _spread),
    Template("residual", "Residual vs a related field", "residual", ("signal", "pair"),
             "group_rank(ts_regression(z(A), z(B), L, rettype=0), group).", _residual),
    Template("gated", "Gate-conditioned signal", "regime-conditioned", ("signal", "gate"),
             "trade_when(ts_rank(G, L) > 0.5, own-history(X), -1).", _gated),
    Template("low_uncertainty", "Signal weighted by low uncertainty", "within-dataset interaction",
             ("signal", "risk"), "own-history(X) * (1 - rank(R)).", _low_uncertainty),
    Template("risk_alone", "Uncertainty rising", "change", ("risk",),
             "-group_rank(ts_zscore(R, L), group).", _risk_alone, False),
]
TEMPLATE_BY_KEY = {t.key: t for t in TEMPLATES}


def _is_signal(f: FieldSpec) -> bool:
    return f.role.startswith("signal")


def generate(fields: list[FieldSpec], template_keys: list[str], ctx_list: list[Ctx],
             pairs: list[tuple[str, str]] | None = None, max_combos_per_template: int = 40) -> list[Candidate]:
    """Expand roles through templates. pairs overrides automatic signal x pair matching."""
    sig = [f for f in fields if _is_signal(f)]
    by_role = {r: [f for f in fields if f.role == r] for r in ROLES}
    by_id = {f.id: f for f in fields}
    out: list[Candidate] = []
    seen: set[str] = set()
    for ctx in ctx_list:
        for key in template_keys:
            t = TEMPLATE_BY_KEY[key]
            if t.needs == ("signal",):
                combos = [(s,) for s in sig]
            elif t.needs == ("risk",):
                combos = [(r,) for r in by_role["risk"]]
            elif t.needs == ("signal", "pair"):
                if pairs:
                    combos = [(by_id[a], by_id[b]) for a, b in pairs if a in by_id and b in by_id]
                else:
                    combos = list(itertools.product(sig, by_role["pair"]))
            else:
                combos = list(itertools.product(sig, by_role[t.needs[1]]))
            for combo in combos[:max_combos_per_template]:
                for c in t.build(*combo, ctx):
                    if c.expression not in seen:
                        seen.add(c.expression)
                        out.append(c)
    return out
