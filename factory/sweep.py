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


def filter_report(fields: list[dict], types=("MATRIX", "VECTOR"), min_coverage: float = 0.0,
                  search: str = "", exclude: str = "") -> dict:
    """Why fields were dropped, for the page: counts by type, and dropped by type/coverage/search."""
    rep = {"MATRIX": 0, "VECTOR": 0, "other": 0, "type": 0, "coverage": 0, "search": 0}
    terms = [t.strip().lower() for t in search.split(",") if t.strip()]
    bad = [t.strip().lower() for t in exclude.split(",") if t.strip()]
    for f in fields:
        typ = (f.get("type") or "MATRIX").upper()
        rep[typ if typ in ("MATRIX", "VECTOR") else "other"] += 1
        if typ not in types:
            rep["type"] += 1
            continue
        cov = f.get("coverage")
        if cov is not None and cov < min_coverage:
            rep["coverage"] += 1
            continue
        text = f"{f['id']} {f.get('description') or ''}".lower()
        if (terms and not any(t in text for t in terms)) or (bad and any(t in text for t in bad)):
            rep["search"] += 1
    return rep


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


def pick(expr: str, choices: dict[str, list[str]], n: int, *, distinct: bool = True, seed: int = 7,
         skip=None, ok=None, pool_cap: int = 50_000) -> dict:
    """Choose up to `n` new alphas from the template with no ticking needed.

    - never the same expression twice, and (distinct=True) never the same field in two blanks;
    - fields are spread out: every field is used once before any field is used twice;
    - skip(expression) -> True drops alphas already simulated; ok(expression) -> False drops ones
      that fail the pre-check. Both are only called on candidates that would otherwise be picked.
    Returns {"picked": [(expression, mapping)], "total": combinations, "known": n, "bad": n}.
    """
    out = {"picked": [], "total": 0, "known": 0, "bad": 0}
    names = find_blanks(expr)
    if not names or any(not choices.get(nm) for nm in names) or n <= 0:
        return out
    pools = [list(dict.fromkeys(choices[nm])) for nm in names]
    rng = random.Random(seed)
    size = 1
    for p in pools:
        size *= len(p)
    if size <= pool_cap:
        cands = list(itertools.product(*pools))
    else:  # too many to list: a repeatable random sample
        seen_c: set = set()
        tries = 0
        while len(seen_c) < pool_cap and tries < pool_cap * 4:
            seen_c.add(tuple(rng.choice(p) for p in pools))
            tries += 1
        cands = list(seen_c)
    if distinct and len(names) > 1:
        cands = [c for c in cands if len(set(c)) == len(c)]
    out["total"] = len(cands) if size <= pool_cap else size
    rng.shuffle(cands)
    used: dict[tuple[int, str], int] = {}
    seen_e: set[str] = set()
    dropped: set[int] = set()
    level = 0
    while len(out["picked"]) < n and len(dropped) < len(cands):
        progressed = False
        for i, c in enumerate(cands):
            if i in dropped:
                continue
            if any(used.get((k, f), 0) > level for k, f in enumerate(c)):
                continue
            dropped.add(i)
            mapping = dict(zip(names, c))
            e = fill(expr, mapping)
            if e in seen_e:
                continue
            seen_e.add(e)
            if skip and skip(e):
                out["known"] += 1
                continue
            if ok and not ok(e):
                out["bad"] += 1
                continue
            out["picked"].append((e, mapping))
            progressed = True
            for k, f in enumerate(c):
                used[(k, f)] = used.get((k, f), 0) + 1
            if len(out["picked"]) >= n:
                break
        level += 1
        if not progressed and level > len(cands):
            break
    return out


def short_tag(prefix: str, i: int, mapping: dict[str, str]) -> str:
    bits = []
    for v in mapping.values():
        ids = [t for t in re.findall(r"[A-Za-z_]\w*", v) if not t.startswith(("vec_", "ts_"))]
        bits.append((ids[-1] if ids else v)[-18:])
    return f"{prefix}{i:03d}-" + "+".join(bits)
