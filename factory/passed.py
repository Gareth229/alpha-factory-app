"""Ready to submit (v3.9): every finished, unsubmitted alpha that passes all submission checks, with a suggested
order under BRAIN's daily limit. Builds on nearpass.assess ("Ready" tier). Submission stays manual."""
from __future__ import annotations

from . import nearpass

DAILY_REGULAR = 4          # BRAIN: 4 regular alphas + 1 SuperAlpha per day
DAILY_SUPER = 1
GENIUS_MAX_PYRAMIDS = 2    # an alpha touching 3+ pyramids counts as 0 for Genius pyramid credit


def pyramids_from_alpha(alpha: dict) -> list[str]:
    """Pyramid names from a BRAIN alpha object, e.g. ["GLB/D1/ANALYST", "GLB/D1/FUNDAMENTAL"]."""
    out = []
    for p in alpha.get("pyramids") or []:
        if isinstance(p, str):
            out.append(p)
        elif isinstance(p, dict):
            name = p.get("name")
            if not name:
                cat = p.get("category")
                cat = (cat.get("name") or cat.get("id")) if isinstance(cat, dict) else cat
                parts = [str(x) for x in (p.get("region"), f"D{p['delay']}" if p.get("delay") is not None else None,
                                          cat) if x]
                name = "/".join(parts)
            if name:
                out.append(str(name).upper())
    return out


def _check_value(checks: list[dict], name: str):
    for c in checks or []:
        if c.get("name") == name:
            return c.get("value")
    return None


def ready(rows: list[dict], submitted_ids: set[str] | None = None) -> list[dict]:
    """Items that pass every check (correlation included) and aren't submitted yet."""
    submitted_ids = submitted_ids or set()
    out = []
    for r in rows:
        if r.get("status") != "DONE" or not r.get("alpha_id") or r.get("submitted") or r["alpha_id"] in submitted_ids:
            continue
        a = nearpass.assess(r)
        if a["tier"] != "Ready":
            continue
        checks = r.get("checks") or []
        pyr = (r.get("metrics") or {}).get("pyramids")
        a.update(prod=_check_value(checks, "PROD_CORRELATION"), self_corr=_check_value(checks, "SELF_CORRELATION"),
                 pyramids=pyr, n_pyramids=(len(pyr) if isinstance(pyr, list) else None),
                 genius_zero=isinstance(pyr, list) and len(pyr) > GENIUS_MAX_PYRAMIDS,
                 two_year=r.get("two_year_sharpe"), expression=r.get("expression"))
        out.append(a)
    return out


def needs_check(rows: list[dict], submitted_ids: set[str] | None = None) -> list[dict]:
    """Rows whose sim gates pass but correlation hasn't been checked: what Refresh sends to BRAIN's check."""
    submitted_ids = submitted_ids or set()
    out = [r for r in rows if r.get("status") == "DONE" and r.get("alpha_id") and not r.get("submitted")
           and r["alpha_id"] not in submitted_ids and nearpass.assess(r)["tier"] == "Needs check"]
    return sorted(out, key=lambda r: -float((r.get("metrics") or {}).get("sharpe") or 0))


def plan(items: list[dict], groups: dict[str, int], best: set[str]) -> list[dict]:
    """Suggested order: one ★ per sibling group, best Sharpe x Fitness first, 4 regular (1 super) per day.
    Siblings of a ★ come after it and will most likely fail self-correlation once it's submitted."""
    def score(a):
        return (0 if a.get("genius_zero") else 1, (a.get("sharpe") or 0) * (a.get("fitness") or 0))
    stars = sorted([a for a in items if a["alpha_id"] in best], key=score, reverse=True)
    reg_n = sup_n = 0
    for a in stars:
        if a.get("kind") == "SUPER":
            a["day"] = sup_n // DAILY_SUPER + 1
            sup_n += 1
        else:
            a["day"] = reg_n // DAILY_REGULAR + 1
            reg_n += 1
        a["order"] = "★ submit"
    for a in items:
        if a["alpha_id"] not in best:
            a["day"] = None
            a["order"] = f"after G{groups.get(a['alpha_id'])}'s ★ (likely self-corr fail)"
    return sorted(items, key=lambda a: (a.get("day") is None, a.get("day") or 99, -score(a)[1]))


def to_text(items: list[dict]) -> str:
    lines = ["Ready to submit (all checks pass; submit by hand on BRAIN)"]
    for a in items:
        day = f"day {a['day']}" if a.get("day") else a.get("order", "")
        pyr = a.get("n_pyramids")
        lines.append(f"{a['alpha_id']}  {a.get('kind') or 'REGULAR'}  {a.get('region') or ''}  "
                     f"Sh {a.get('sharpe')}  Fit {a.get('fitness')}  prod {a.get('prod')}  self {a.get('self_corr')}  "
                     f"pyramids {pyr if pyr is not None else '?'}{' (Genius 0)' if a.get('genius_zero') else ''}  "
                     f"{day}  [{a.get('tag') or ''} / {a.get('batch') or ''}]")
    return "\n".join(lines)
