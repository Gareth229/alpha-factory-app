"""Template sweep: paste an alpha with blanks (x, y, z or {name}), fill each blank with every
field of a dataset, and queue the variants.

Kept free of Streamlit so it can be tested.
"""
from __future__ import annotations

import itertools
import random
import re

# {anything} blanks, or bare x / y / z (also X / Y / Z) used as a whole token, not a function name.
_BRACED = re.compile(r"\{([A-Za-z_]\w*)\}")
_BARE = re.compile(r"(?<![\w.])([xyzXYZ])(?![\w(])")


def find_blanks(expr: str) -> list[str]:
    """Blank names in order of first appearance. Braced blanks win; bare x/y/z only when no braces are used."""
    braced = list(dict.fromkeys(_BRACED.findall(expr or "")))
    if braced:
        return braced
    return list(dict.fromkeys(m.lower() for m in _BARE.findall(expr or "")))


def fill(expr: str, mapping: dict[str, str]) -> str:
    """Replace every blank with its field expression."""
    if _BRACED.search(expr):
        return _BRACED.sub(lambda m: mapping.get(m.group(1), m.group(0)), expr)
    return _BARE.sub(lambda m: mapping.get(m.group(1).lower(), m.group(0)), expr)


def field_expr(field: dict, vector_op: str = "vec_avg", backfill: int = 0) -> str:
    """How a field goes into the template: vector fields are reduced first; optional ts_backfill."""
    fid = field["id"]
    out = f"{vector_op}({fid})" if (field.get("type") or "").upper() == "VECTOR" and vector_op else fid
    if backfill:
        out = f"ts_backfill({out}, {int(backfill)})"
    return out


def filter_fields(fields: list[dict], types=("MATRIX", "VECTOR"), min_coverage: float = 0.0,
                  search: str = "", exclude: str = "") -> list[dict]:
    out = []
    terms = [t.strip().lower() for t in search.split(",") if t.strip()]
    bad = [t.strip().lower() for t in exclude.split(",") if t.strip()]
    for f in fields:
        typ = (f.get("type") or "MATRIX").upper()
        if typ not in types:
            continue
        cov = f.get("coverage")
        if cov is not None and cov < min_coverage:
            continue
        text = f"{f['id']} {f.get('description') or ''}".lower()
        if terms and not any(t in text for t in terms):
            continue
        if bad and any(t in text for t in bad):
            continue
        out.append(f)
    return out


def expand(expr: str, choices: dict[str, list[str]], *, distinct: bool = True, cap: int = 200,
           seed: int = 7) -> tuple[list[tuple[str, dict[str, str]]], int]:
    """Every combination of choices for the blanks in `expr`.

    Returns (variants, total_possible). When there are more than `cap`, a random but
    repeatable sample of `cap` is returned so wide datasets don't flood the queue.
    distinct=True skips combinations that put the same field in two blanks.
    """
    names = find_blanks(expr)
    if not names or any(not choices.get(n) for n in names):
        return [], 0
    pools = [choices[n] for n in names]
    combos = itertools.product(*pools)
    if distinct and len(names) > 1:
        combos = (c for c in combos if len(set(c)) == len(c))
    combos = list(combos)
    total = len(combos)
    if total > cap:
        combos = random.Random(seed).sample(combos, cap)
    seen, out = set(), []
    for c in combos:
        mapping = dict(zip(names, c))
        e = fill(expr, mapping)
        if e not in seen:
            seen.add(e)
            out.append((e, mapping))
    return out, total


def short_tag(prefix: str, i: int, mapping: dict[str, str]) -> str:
    bits = []
    for v in mapping.values():
        ids = [t for t in re.findall(r"[A-Za-z_]\w*", v) if not t.startswith(("vec_", "ts_"))]
        bits.append((ids[-1] if ids else v)[-18:])
    return f"{prefix}{i:03d}-" + "+".join(bits)
