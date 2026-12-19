"""Static configuration: paths, region presets, local gates, operator lists.

Everything here is a default. The live API (OPTIONS /simulations, GET /operators)
overrides allowed values once you are signed in.
"""
from __future__ import annotations

import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("ALPHA_FACTORY_DATA", APP_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "factory.sqlite3"

API_URL = os.environ.get("BRAIN_API_URL", "https://api.worldquantbrain.com")
PLATFORM_URL = os.environ.get("BRAIN_URL", "https://platform.worldquantbrain.com")
KEYRING_SERVICE = "alpha-factory-brain"

LOOKBACKS = [5, 10, 20, 60, 120, 252]

# ---------------------------------------------------------------------------
# Region presets. universe/neutralization are suggestions; if the live
# OPTIONS list doesn't contain them the UI falls back to the first allowed one.
# group = grouping used *inside* template expressions.
# ---------------------------------------------------------------------------
CARTESIAN = "densify(group_cartesian_product(country, industry))"

REGION_PRESETS: dict[str, dict] = {
    "USA": dict(universe="TOP3000", delay=1, decay=4, truncation=0.08, neutralization="SUBINDUSTRY",
                maxTrade="OFF", group="subindustry",
                note="Most crowded region; prod correlation is the usual failure. Favor less-used datasets."),
    "GLB": dict(universe="TOP3000", delay=1, decay=4, truncation=0.08, neutralization="INDUSTRY",
                maxTrade="ON", group=CARTESIAN,
                note="Iterate on TOP3000, re-run winners on MINVOL1M. AMER/APAC/EMEA Sharpe each >= 1. Use ratios, not raw prices."),
    "EUR": dict(universe="TOP2500", delay=1, decay=4, truncation=0.08, neutralization="INDUSTRY",
                maxTrade="OFF", group=CARTESIAN,
                note="Double-neutralize country x industry. On TOP2500 also check TOP800."),
    "ASI": dict(universe="MINVOL1M", delay=1, decay=4, truncation=0.08, neutralization="INDUSTRY",
                maxTrade="ON", group=CARTESIAN,
                note="Robust Universe must keep >= 90% of Sharpe/returns; Japan robustness Sharpe >= 1. Avoid size multipliers."),
    "CHN": dict(universe="TOP2000U", delay=1, decay=4, truncation=0.08, neutralization="INDUSTRY",
                maxTrade="OFF", group="industry",
                note="D1 Sharpe >= 2.08 and returns >= 8%. Short-selling restricted: -alpha is not the opposite alpha."),
    "JPN": dict(universe="TOP1200", delay=1, decay=4, truncation=0.08, neutralization="INDUSTRY",
                maxTrade="ON", group="industry",
                note="Weak momentum, stronger seasonality. Check before/after Covid."),
    "KOR": dict(universe="TOP600", delay=1, decay=6, truncation=0.08, neutralization="INDUSTRY",
                maxTrade="ON", group="industry",
                note="Turnover < 30%. -alpha is not the opposite alpha: the sign-flip twin is queued automatically."),
    "TWN": dict(universe="TOP500", delay=1, decay=6, truncation=0.08, neutralization="INDUSTRY",
                maxTrade="ON", group="industry",
                note="Margin >= 10 bps. -alpha is not the opposite alpha: the sign-flip twin is queued automatically."),
    "HKG": dict(universe="TOP800", delay=1, decay=6, truncation=0.08, neutralization="INDUSTRY",
                maxTrade="ON", group="industry",
                note="Turnover < 30%."),
    "IND": dict(universe="TOP500", delay=1, decay=6, truncation=0.08, neutralization="INDUSTRY",
                maxTrade="OFF", group="industry",
                note="Turnover cap 40%, aim < 20% with high margin. Robust-universe Sharpe >= 1."),
    "AMR": dict(universe="TOP600", delay=1, decay=6, truncation=0.08, neutralization="COUNTRY",
                maxTrade="OFF", group="densify(group_cartesian_product(country, sector))",
                note="High costs, margin matters. Watch Canadian materials/energy/financials skew."),
    "MEA": dict(universe="TOP300", delay=1, decay=6, truncation=0.08, neutralization="SECTOR",
                maxTrade="ON", group="densify(group_cartesian_product(country, sector))",
                note="Don't rely on price-volume alone. Compare before/after 2018."),
}

SIGN_FLIP_REGIONS = {"TWN", "KOR", "CHN"}

FALLBACK_OPTIONS = {
    "region": list(REGION_PRESETS),
    "universe": ["TOP200", "TOP500", "TOP800", "TOP1000", "TOP1200", "TOP2000", "TOP2000U", "TOP2500",
                 "TOP3000", "TOPSP500", "TOPDIV3000", "TOP600", "TOP300", "MINVOL1M", "MINVOL10M",
                 "ILLIQUID_MINVOL1M", "TOPCS1600"],
    "neutralization": ["NONE", "MARKET", "SECTOR", "INDUSTRY", "SUBINDUSTRY", "COUNTRY",
                       "STATISTICAL", "CROWDING", "FAST", "SLOW", "SLOW_AND_FAST"],
    "delay": [0, 1],
    "pasteurization": ["ON", "OFF"],
    "unitHandling": ["VERIFY"],
    "nanHandling": ["OFF", "ON"],
    "maxTrade": ["OFF", "ON"],
}

BASE_SETTINGS = dict(
    instrumentType="EQUITY",
    pasteurization="ON",
    unitHandling="VERIFY",
    nanHandling="OFF",
    language="FASTEXPR",
    visualization=False,
    testPeriod="P0Y",
    simulationMode="FULL",
)

# SuperAlpha extras (official API doc lists both; defaults from WorldQuant's ace_lib).
SUPER_DEFAULTS = dict(selectionHandling="POSITIVE", selectionLimit=100)
SUPER_SELECTION_HANDLING = ["POSITIVE"]      # OPTIONS /simulations replaces this once signed in
SUPER_TO_RANGE = (0.02, 0.40)                # SuperAlpha turnover gate: 2% <= TO < 40% (BRAIN docs)
DAILY_SUPER_SUBMIT_LIMIT = 1
SUPER_MIN_SUBMISSIONS = 100                  # BRAIN docs: SuperAlpha access after 100 submitted alphas

# ---------------------------------------------------------------------------
# Local gates (consultant). The platform's own checks (is.checks) are the
# authority; these only colour the table and add region rules the API omits.
# ---------------------------------------------------------------------------
GATES_D1 = dict(sharpe=1.58, fitness=1.0, to_min=0.01, to_max=0.70)
GATES_D0 = dict(sharpe=2.69, fitness=1.5, to_min=0.01, to_max=0.70)
REGION_EXTRA_GATES = {
    "CHN": {1: dict(sharpe=2.08, returns=0.08), 0: dict(sharpe=3.5, returns=0.12, fitness=1.5)},
    "KOR": {1: dict(to_max=0.30), 0: dict(to_max=0.30)},
    "HKG": {1: dict(to_max=0.30), 0: dict(to_max=0.30)},
    "TWN": {1: dict(margin_bps=10), 0: dict(margin_bps=10)},
    "IND": {1: dict(to_max=0.40), 0: dict(to_max=0.40)},
}
SINGLE_DATASET_2Y_SHARPE = 2.38          # D1; ~2.02 if turnover < 30%
DAILY_SUBMIT_LIMIT = 4

# ---------------------------------------------------------------------------
# Operators. Gold sees ~45% of operators. DENY = known unavailable on Gold.
# KNOWN = operators we've seen in Gold docs. Anything else -> "verify".
# The live GET /operators list replaces KNOWN when you are signed in.
# ---------------------------------------------------------------------------
GOLD_DENY = {"vector_neut", "regression_neut", "group_median", "ts_median", "vec_choose",
             "vec_ir", "vec_percentage", "ts_skewness"}
KNOWN_OPERATORS = {
    # arithmetic / logical
    "abs", "add", "subtract", "multiply", "divide", "inverse", "log", "sqrt", "power", "signed_power",
    "sign", "max", "min", "reverse", "densify", "if_else", "is_nan", "not", "and", "or",
    "less", "greater", "equal", "not_equal", "less_equal", "greater_equal", "s_log_1p", "exp",
    # time series
    "ts_mean", "ts_sum", "ts_std_dev", "ts_rank", "ts_zscore", "ts_delta", "ts_delay", "ts_corr",
    "ts_covariance", "ts_decay_linear", "ts_decay_exp_window", "ts_backfill", "ts_min", "ts_max",
    "ts_arg_min", "ts_arg_max", "ts_product", "ts_quantile", "ts_regression", "ts_step",
    "ts_av_diff", "ts_count_nans", "ts_scale", "ts_returns", "ts_target_tvr_decay",
    "ts_target_tvr_hump", "ts_target_tvr_delta_limit", "days_from_last_change", "kth_element",
    "last_diff_value", "hump", "hump_decay", "jump_decay", "ts_kurtosis",
    # cross-sectional
    "rank", "zscore", "scale", "normalize", "quantile", "winsorize", "truncate", "tail",
    "bucket", "trade_when", "rank_by_side",
    # group
    "group_rank", "group_zscore", "group_neutralize", "group_mean", "group_sum", "group_count",
    "group_max", "group_min", "group_scale", "group_backfill", "group_cartesian_product",
    "group_normalize", "group_std_dev",
    # vector
    "vec_avg", "vec_sum", "vec_max", "vec_min", "vec_count", "vec_stddev", "vec_range",
    "vec_norm",
}
# Operators that don't count toward the operator cap (BRAIN Power Pool rule).
EXEMPT_OPERATORS = {"ts_backfill", "group_backfill"}
TS_OPERATORS = {o for o in KNOWN_OPERATORS if o.startswith("ts_")} | {
    "days_from_last_change", "kth_element", "hump_decay", "jump_decay", "last_diff_value"}
TS_LAYER_OPERATORS = TS_OPERATORS - {"ts_backfill"}
VECTOR_OPERATORS = {o for o in KNOWN_OPERATORS if o.startswith("vec_")}
GROUPING_FIELDS = {"country", "industry", "subindustry", "sector", "market", "exchange", "currency"}
EXPRESSION_KEYWORDS = {"true", "false", "nan", "NaN", "range", "std", "driver", "rettype", "lag",
                       "buckets", "rate", "filter", "useStd", "limit", "lower", "upper", "newval",
                       "scale", "longscale", "shortscale", "hump", "mode", "k", "ignore",
                       "target_tvr", "sigma", "skipBoth", "NaNGroup", "gaussian", "uniform", "cauchy",
                       "dense", "factor", "constant"}
