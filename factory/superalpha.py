"""SuperAlpha building blocks: starter selection/combo code and the account's SELECTION/COMBO operators.

A SuperAlpha has two pieces of code (official BRAIN API doc):
  selection: which of your submitted alphas go in (filtered and ranked, up to selectionLimit)
  combo:     how their positions are weighted into one book
Operator syntax below comes from GET /operators on the user's own account (scope COMBO / SELECTION).
Selection variables that work (from 483 submitted SuperAlphas and free previews, Dec 2026): turnover,
prod_correlation, self_correlation, operator_count, long_count, short_count, decay, truncation, own,
datafield_count, datacategory_count, dataset_count, datasets, datafields, classifications, category,
competitions, tags, universe, favorite, author_* . NOT valid: sharpe, fitness, returns, margin.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Snippet:
    name: str
    code: str
    note: str
    verified: bool          # True = operator syntax taken from the account's operator list


COMBO_TEMPLATES = [
    Snippet("combo_a, 1 year, algo1", "combo_a(alpha, nlength = 250, mode = 'algo1')",
            "Weights each alpha by its recent return against its variability over the last 250 days.", True),
    Snippet("combo_a, 1 year, algo2", "combo_a(alpha, nlength = 250, mode = 'algo2')",
            "Same inputs, a different performance/stability trade-off.", True),
    Snippet("combo_a, 1 year, algo3", "combo_a(alpha, nlength = 250, mode = 'algo3')",
            "Third weighting scheme. Simulate all three once and keep the steadiest 2-year PnL.", True),
    Snippet("combo_a, 2 years, algo1", "combo_a(alpha, nlength = 500, mode = 'algo1')",
            "Longer memory: slower weight changes, lower turnover, reacts late to decay.", True),
    Snippet("combo_a, 6 months, algo1", "combo_a(alpha, nlength = 120, mode = 'algo1')",
            "Shorter memory: chases what worked lately. Higher turnover; check the 2-40% gate.", True),
    Snippet("IR weights, 1 year", "stats = generate_stats(alpha); ts_ir(stats.returns, 250)",
            "Weights each alpha by its 1-year information ratio (generate_stats + ts_ir).", True),
    Snippet("IR agreement 6m x 1y", "stats = generate_stats(alpha); zscore(ts_ir(stats.returns, 120)) * "
            "zscore(ts_ir(stats.returns, 250))", "Weights alphas whose short and long IR agree.", True),
]

SELECTION_TEMPLATES = [
    Snippet("Unique vs prod pool", "(self_correlation < 0.5) * (1 - prod_correlation)",
            "Ranks alphas by distance from the production pool, below 0.5 self-correlation.", True),
    Snippet("Simple and multi-category", "(operator_count <= 8) * (datacategory_count >= 2) * (1 - self_correlation)",
            "Simple alphas that mix data categories, least self-correlated first.", True),
    Snippet("Low-turnover sleeve", "(turnover < 0.2) * (1 - prod_correlation)",
            "Cheap-to-trade components; helps fitness.", True),
    Snippet("Breadth", "(long_count + short_count) * (self_correlation < 0.6) * (prod_correlation < 0.7)",
            "Wide books first, with correlation caps.", True),
    Snippet("By dataset", 'in(datasets, "your_dataset_id")',
            "Only alphas built on one dataset (put your dataset id in the quotes).", True),
]

SUPER_IDEAS = [
    "Mix datasets, not variants: a SuperAlpha of five analyst alphas is one bet with five names.",
    "Prefer components with low pairwise PnL correlation (Results: tick several rows to see their correlation table).",
    "Turnover gate is 2% to 40% for SuperAlphas. combo_a with short nlength raises turnover.",
    "BRAIN gives SuperAlpha access after 100 submitted alphas (Gold included). Below that, the sim is refused.",
    "One SuperAlpha submission per day.",
]


def op_reference(defs: list[dict], scope: str) -> list[dict]:
    """Operators whose scope includes SELECTION or COMBO, from the saved /operators definitions."""
    scope = scope.upper()
    out = []
    for o in defs or []:
        sc = o.get("scope") or []
        if isinstance(sc, str):
            sc = [x.strip() for x in sc.split(",")]
        if scope in [str(x).upper() for x in sc]:
            out.append({"operator": o.get("name"), "category": o.get("category", ""),
                        "syntax": o.get("definition", ""), "what it does": (o.get("description") or "")[:220]})
    only = [r for r in out if r["category"] in ("Reduce", "Special", "Group", "Transformational", "Logical")]
    rest = [r for r in out if r not in only]
    return only + rest


def compact_defs(ops: list[dict]) -> list[dict]:
    """What to keep from GET /operators for the reference tables (small enough for the kv store)."""
    keep = []
    for o in ops or []:
        if not isinstance(o, dict) or not o.get("name"):
            continue
        keep.append({k: o.get(k) for k in ("name", "category", "scope", "definition", "description")})
    return keep
