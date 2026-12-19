"""Parse what you paste from Claude into queue items.

Accepted formats, auto-detected:
1. JSON Lines (one object per line) or a JSON array. Keys: expr (or expression/regular),
   tag, batch, mechanism, rationale, sign, plus settings either flat (region, universe,
   delay, decay, truncation, neutralization, maxTrade, nanHandling, pasteurization,
   testPeriod) or nested under "settings". A SuperAlpha line has "type": "SUPER" (or just
   "selection" and "combo" keys) instead of expr; selectionHandling/selectionLimit are settings.
2. A normal Claude reply: every ``` code block becomes one alpha. The nearest
   "Alpha N" heading above it becomes the tag; the line after the heading becomes
   the rationale; "SIGN?" and "common factor" are picked up.
3. Plain text: expressions separated by blank lines.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

SETTING_KEYS = {
    "region": "region", "universe": "universe", "delay": "delay", "decay": "decay",
    "truncation": "truncation", "neutralization": "neutralization", "maxtrade": "maxTrade",
    "max_trade": "maxTrade", "nanhandling": "nanHandling", "nan_handling": "nanHandling",
    "pasteurization": "pasteurization", "testperiod": "testPeriod", "test_period": "testPeriod",
    "unithandling": "unitHandling", "instrumenttype": "instrumentType", "language": "language",
    "simulationmode": "simulationMode", "selectionhandling": "selectionHandling",
    "selection_handling": "selectionHandling", "selectionlimit": "selectionLimit",
    "selection_limit": "selectionLimit", "componentactivation": "componentActivation",
}


@dataclass
class Parsed:
    expression: str
    tag: str = ""
    batch: str = ""
    mechanism: str = ""
    rationale: str = ""
    sign_note: str = ""
    settings: dict = field(default_factory=dict)
    kind: str = "REGULAR"          # "SUPER": expression is the combo, selection holds the selection
    selection: str = ""


def _settings_from(obj: dict) -> dict:
    s = {}
    src = dict(obj.get("settings") or {})
    src.update({k: v for k, v in obj.items() if k.lower().replace("-", "_") in SETTING_KEYS or k.lower() in SETTING_KEYS})
    for k, v in src.items():
        key = SETTING_KEYS.get(k.lower(), SETTING_KEYS.get(k.lower().replace("-", "_"), k))
        if isinstance(v, bool) and key in ("maxTrade", "nanHandling", "pasteurization"):
            v = "ON" if v else "OFF"
        s[key] = v
    return s


def _from_json(text: str) -> list[Parsed] | None:
    t = text.strip()
    objs = None
    if t.startswith("["):
        try:
            objs = json.loads(t)
        except ValueError:
            return None
    elif t.startswith("{"):
        objs = []
        for line in t.splitlines():
            line = line.strip().rstrip(",")
            if not line:
                continue
            try:
                objs.append(json.loads(line))
            except ValueError:
                try:
                    return [_obj(json.loads(t))]
                except ValueError:
                    return None
    if objs is None:
        return None
    return [_obj(o) for o in objs if isinstance(o, dict) and (o.get("expr") or o.get("expression") or o.get("regular")
                                                              or o.get("combo") or o.get("selection"))]


def _obj(o: dict) -> Parsed:
    sign = o.get("sign") or o.get("sign_note") or ""
    if sign is True:
        sign = "SIGN?"
    common = dict(tag=str(o.get("tag") or o.get("id") or o.get("name") or ""), batch=str(o.get("batch") or ""),
                  mechanism=str(o.get("mechanism") or ""), rationale=str(o.get("rationale") or o.get("idea") or ""),
                  sign_note=str(sign), settings=_settings_from(o))
    if str(o.get("type") or "").upper() == "SUPER" or o.get("combo") or o.get("selection"):
        return Parsed(expression=str(o.get("combo") or "").strip(), kind="SUPER",
                      selection=str(o.get("selection") or "").strip(), **common)
    expr = o.get("expr") or o.get("expression") or o.get("regular") or ""
    return Parsed(expression=str(expr).strip(), **common)


HEADING = re.compile(r"^\s*(?:#+\s*)?\**\s*(Alpha\s*[\w\-\.]+)", re.I)
FENCE = re.compile(r"```[a-zA-Z]*\n(.*?)```", re.S)


def _from_codeblocks(text: str) -> list[Parsed]:
    out = []
    for m in FENCE.finditer(text):
        body = m.group(1).strip()
        if not body:
            continue
        before = text[:m.start()].splitlines()
        tag, rationale, ctx_lines = "", "", []
        for i in range(len(before) - 1, max(-1, len(before) - 12), -1):
            h = HEADING.match(before[i])
            if h:
                tag = h.group(1).replace(" ", "")
                ctx_lines = [l.strip(" *_") for l in before[i:] if l.strip()]
                rest = [l for l in ctx_lines[1:] if l]
                if rest:
                    rationale = rest[0]
                elif len(ctx_lines[0]) > len(h.group(0)) + 3:
                    rationale = ctx_lines[0][len(h.group(0)):].strip(" *:-—")
                break
            if FENCE.search("\n".join(before[i:])):
                break
        ctx = " ".join(ctx_lines)
        sign = " ".join(x for x in ("SIGN?" if "SIGN?" in ctx else "",
                                    "common factor" if "common factor" in ctx.lower() else "") if x)
        mech = ""
        mm = re.search(r"\[?(level|change|vs-own-history|vs-peers|dispersion/stability|event-gated|"
                       r"within-dataset interaction|residual|regime-conditioned)\]?", ctx, re.I)
        if mm:
            mech = mm.group(1).lower()
        rationale = re.sub(r"\*+|\[[^\]]*\]|SIGN\?|common factor", "", rationale, flags=re.I).strip(" .:-")
        out.append(Parsed(expression=body, tag=tag, rationale=rationale, sign_note=sign, mechanism=mech))
    return out


def parse(text: str) -> list[Parsed]:
    if not text or not text.strip():
        return []
    js = _from_json(text)
    if js is not None:
        return js
    if "```" in text:
        return _from_codeblocks(text)
    chunks = [c.strip() for c in re.split(r"\n\s*\n", text) if c.strip()]
    return [Parsed(expression=c) for c in chunks]
