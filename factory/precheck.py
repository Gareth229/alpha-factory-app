"""Static pre-check of Fast Expressions before they cost a simulation.

Catches: unbalanced brackets, Gold-denied operators, unknown operators,
field IDs not in the loaded field list, VECTOR fields not wrapped in vec_*,
MATRIX fields inside vec_*, missing time-series layer, operator/field caps,
low-coverage fields without ts_backfill, and a few known no-op patterns.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .config import (EXEMPT_OPERATORS, EXPRESSION_KEYWORDS, GOLD_DENY, GROUPING_FIELDS, KNOWN_OPERATORS,
                     TS_LAYER_OPERATORS, VECTOR_OPERATORS)

IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_\.]*")
NUMBER = re.compile(r"\d+\.?\d*(?:[eE][-+]?\d+)?|\.\d+")
BINARY_OPS = ["&&", "||", "==", "!=", ">=", "<=", ">", "<", "+", "-", "*", "/", "^", "?", "%"]


@dataclass
class Token:
    kind: str      # ident | number | op | ( | ) | , | = | ; | str
    text: str
    pos: int


@dataclass
class Analysis:
    operators: list[str] = field(default_factory=list)       # every call, incl repeats
    arithmetic: list[str] = field(default_factory=list)      # binary/unary arithmetic & comparisons
    fields: list[str] = field(default_factory=list)          # distinct field ids in order
    variables: list[str] = field(default_factory=list)
    field_contexts: dict = field(default_factory=dict)       # field -> set of enclosing calls
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def op_count(self) -> int:
        return sum(1 for o in self.operators if o not in EXEMPT_OPERATORS) + len(self.arithmetic)

    @property
    def nongroup_fields(self) -> list[str]:
        return [f for f in self.fields if f.lower() not in GROUPING_FIELDS]

    @property
    def status(self) -> str:
        return "ERROR" if self.errors else ("WARN" if self.warnings else "OK")

    def summary(self) -> str:
        return "; ".join(self.errors + self.warnings) or "OK"


def tokenize(expr: str) -> list[Token]:
    toks: list[Token] = []
    i, n = 0, len(expr)
    while i < n:
        c = expr[i]
        if c.isspace():
            i += 1
            continue
        if c == "#":                                  # comment to end of line
            while i < n and expr[i] != "\n":
                i += 1
            continue
        if c in "\"'":
            j = expr.find(c, i + 1)
            j = n - 1 if j == -1 else j
            toks.append(Token("str", expr[i:j + 1], i))
            i = j + 1
            continue
        m = NUMBER.match(expr, i)
        if m and (c.isdigit() or c == "."):
            toks.append(Token("number", m.group(), i))
            i = m.end()
            continue
        m = IDENT.match(expr, i)
        if m:
            toks.append(Token("ident", m.group(), i))
            i = m.end()
            continue
        if c in "(),;":
            toks.append(Token(c, c, i))
            i += 1
            continue
        for op in BINARY_OPS:
            if expr.startswith(op, i):
                toks.append(Token("op", op, i))
                i += len(op)
                break
        else:
            if c == "=":
                toks.append(Token("=", c, i))
                i += 1
            elif c == ":":
                toks.append(Token("op", ":", i))
                i += 1
            else:
                toks.append(Token("unknown", c, i))
                i += 1
    return toks


def analyze(expr: str, *, field_index: dict[str, dict] | None = None, allowed_ops: set[str] | None = None,
            op_cap: int | None = None, field_cap: int | None = None, require_ts: bool = True) -> Analysis:
    a = Analysis()
    toks = tokenize(expr)
    allowed = allowed_ops or KNOWN_OPERATORS
    depth = 0
    call_stack: list[str | None] = []
    seen_fields: list[str] = []

    # variables: ident '=' at statement start
    stmt_start = True
    for i, t in enumerate(toks):
        if stmt_start and t.kind == "ident" and i + 1 < len(toks) and toks[i + 1].kind == "=":
            a.variables.append(t.text)
        stmt_start = t.kind == ";"

    prev: Token | None = None
    for i, t in enumerate(toks):
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        if t.kind == "unknown":
            a.errors.append(f"Unexpected character '{t.text}'")
        elif t.kind == "(":
            depth += 1
            call_stack.append(prev.text if prev is not None and prev.kind == "ident" else None)
        elif t.kind == ")":
            depth -= 1
            if call_stack:
                call_stack.pop()
            if depth < 0:
                a.errors.append("Unbalanced brackets: ')' without '('")
                depth = 0
        elif t.kind == "op":
            is_unary = t.text == "-" and (prev is None or prev.kind in ("op", "(", ",", "=", ";"))
            if is_unary:
                if nxt is not None and nxt.kind != "number":
                    a.arithmetic.append("neg")
            elif t.text != ":":
                a.arithmetic.append(t.text)
        elif t.kind == "ident":
            name = t.text
            if nxt is not None and nxt.kind == "(":
                a.operators.append(name)
            elif nxt is not None and nxt.kind == "=" and depth > 0:
                pass                                  # keyword argument e.g. rettype=0
            elif name in a.variables or name in EXPRESSION_KEYWORDS or name.lower() in ("nan", "inf"):
                pass
            else:
                if name not in seen_fields:
                    seen_fields.append(name)
                ctx = next((c for c in reversed(call_stack) if c is not None), None)
                inner = call_stack[-1] if call_stack else None
                a.field_contexts.setdefault(name, []).append((inner, ctx, list(call_stack)))
        prev = t
    if depth != 0:
        a.errors.append(f"Unbalanced brackets: {depth} '(' not closed")
    a.fields = seen_fields

    # operators
    for op in sorted(set(a.operators)):
        if op in GOLD_DENY:
            a.errors.append(f"{op} is not available on Gold")
        elif allowed_ops and op not in allowed_ops:
            a.errors.append(f"{op}: not in your account's operator list")
        elif op not in allowed:
            a.warnings.append(f"{op}: unknown operator, verify in Operators")

    # fields
    idx = field_index or {}
    for f in a.fields:
        if f.lower() in GROUPING_FIELDS:
            continue
        info = idx.get(f)
        if idx and info is None:
            a.errors.append(f"{f}: not in the loaded field list")
            continue
        if info is None:
            continue
        ftype = (info.get("type") or "").upper()
        contexts = a.field_contexts.get(f, [])
        if ftype == "VECTOR" and any(inner not in VECTOR_OPERATORS for inner, _, _ in contexts):
            a.errors.append(f"{f} is VECTOR: wrap it directly in vec_avg/vec_max/... first")
        if ftype == "MATRIX" and any(inner in VECTOR_OPERATORS for inner, _, _ in contexts):
            a.errors.append(f"{f} is MATRIX: remove the vec_* wrapper")
        cov = info.get("coverage")
        if cov is not None and cov < 0.7 and not any("ts_backfill" in stack for _, _, stack in contexts):
            a.warnings.append(f"{f} coverage {cov:.0%} < 70% and no ts_backfill")
    if not idx and a.nongroup_fields:
        a.warnings.append("field list not loaded for this region: field IDs unchecked")

    # structure
    if require_ts and not any(o in TS_LAYER_OPERATORS for o in a.operators):
        a.warnings.append("no time-series layer (ts_rank/ts_zscore/ts_decay_linear/...)")
    if op_cap is not None and a.op_count > op_cap:
        a.errors.append(f"{a.op_count} operators > cap {op_cap}")
    if field_cap is not None and len(a.nongroup_fields) > field_cap:
        a.errors.append(f"{len(a.nongroup_fields)} non-grouping fields > cap {field_cap}")
    for m in re.finditer(r"tail\(([^()]*)\)", expr):
        args = m.group(1)
        lo = re.search(r"lower\s*=\s*([-\d.]+)", args)
        hi = re.search(r"upper\s*=\s*([-\d.]+)", args)
        if lo and hi and float(lo.group(1)) == float(hi.group(1)):
            a.warnings.append("tail() with lower == upper does nothing")
        if "std" in args:
            a.errors.append("tail() has no std= argument")
    return a


def sign_flip(expr: str) -> str:
    """Return the negated alpha. For multi-statement code, negate the last statement."""
    parts = [p for p in expr.strip().rstrip(";").split(";")]
    last = parts[-1].strip()
    m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)", last)
    if m:                                    # last line is an assignment: negate the variable
        return expr.strip().rstrip(";") + f";\n-({m.group(1)})"
    parts[-1] = ("\n" if len(parts) > 1 else "") + f"-({last})"
    return ";".join(parts)


def _balanced(text: str) -> str:
    """'' if brackets and quotes balance, else what's wrong."""
    depth = {"(": 0, "[": 0, "{": 0}
    close = {")": "(", "]": "[", "}": "{"}
    quote = ""
    for c in text:
        if quote:
            if c == quote:
                quote = ""
            continue
        if c in "\"'":
            quote = c
        elif c in depth:
            depth[c] += 1
        elif c in close:
            depth[close[c]] -= 1
            if depth[close[c]] < 0:
                return f"unexpected '{c}'"
    if quote:
        return "unclosed quote"
    bad = [k for k, v in depth.items() if v]
    return f"unbalanced '{bad[0]}'" if bad else ""


def analyze_super(selection: str, combo: str, *, region: str = "", allowed_ops: set[str] | None = None) -> Analysis:
    """Light check for SuperAlpha code. Selection and combo use their own operator sets (combo_a, self_corr,
    generate_stats, reduce_*...), so field checks don't apply. Unknown calls are warnings, not errors:
    the free selection preview and BRAIN's own validation are the authority."""
    a = Analysis()
    for name, code in (("selection", selection), ("combo", combo)):
        code = (code or "").strip()
        if not code:
            a.errors.append(f"{name} is empty")
            continue
        why = _balanced(code)
        if why:
            a.errors.append(f"{name}: {why}")
        calls = re.findall(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(", code)
        a.operators += calls
        if allowed_ops:
            unknown = sorted({c for c in calls if c not in allowed_ops})
            if unknown:
                a.warnings.append(f"{name}: not in your operator list ({', '.join(unknown)}); verify")
    if selection and re.search(r"(?<![\w.])(sharpe|fitness|returns|margin)(?![\w(])", selection):
        a.errors.append("selection: sharpe/fitness/returns/margin are not selection variables on BRAIN")
    return a
