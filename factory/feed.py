"""BRAIN account feed: announcements, competitions, pyramid multipliers and theme datasets.

The app fetches these with the user's own BRAIN session and keeps a copy for Claude in outbox/brain/.
Response shapes come from open-source BRAIN clients, not the official doc, so every reader here is defensive.
"""
from __future__ import annotations

import html
import json
import re
import time
from typing import Any

from . import store

KV_KEY = "brain_feed"
FEED_REGIONS = {"USA": "TOP3000", "GLB": "MINVOL1M", "EUR": "TOP2500", "ASI": "MINVOL1M", "IND": "TOP500"}


def html_to_text(s: str) -> str:
    s = re.sub(r"(?i)<\s*(br|/p|/div|/li|/h\d)\s*/?>", "\n", s or "")
    s = re.sub(r"(?i)<li[^>]*>", "\n- ", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n\n", s)
    return s.strip()


def _results(js: Any) -> list:
    if isinstance(js, list):
        return js
    if isinstance(js, dict):
        for k in ("results", "messages", "competitions", "pyramids", "data"):
            if isinstance(js.get(k), list):
                return js[k]
    return []


def _first(d: dict, *keys, default=""):
    for k in keys:
        v = d.get(k)
        if v not in (None, ""):
            return v
    return default


def norm_messages(js: Any) -> list[dict]:
    out = []
    for m in _results(js):
        if not isinstance(m, dict):
            continue
        body = _first(m, "description", "body", "content", "text", "message")
        out.append({
            "id": str(_first(m, "id", default="")),
            "title": html_to_text(str(_first(m, "title", "subject", "name", default="(no title)"))),
            "date": str(_first(m, "dateCreated", "createdAt", "created", "date", "dateSent", default=""))[:19],
            "type": str(_first(m, "type", "category", default="")),
            "text": html_to_text(body if isinstance(body, str) else json.dumps(body)),
        })
    return sorted(out, key=lambda x: x["date"], reverse=True)


def norm_competitions(js: Any) -> list[dict]:
    out = []
    for c in _results(js):
        if not isinstance(c, dict):
            continue
        out.append({
            "id": str(_first(c, "id", default="")),
            "name": str(_first(c, "name", "title", default="")),
            "status": str(_first(c, "status", "participationStatus", default="")),
            "start": str(_first(c, "dateStart", "startDate", "start", default=""))[:10],
            "end": str(_first(c, "dateEnd", "endDate", "end", default=""))[:10],
            "text": html_to_text(str(_first(c, "description", "summary", default="")))[:600],
        })
    return out


def norm_multipliers(js: Any) -> list[dict]:
    """Flatten any dicts carrying a 'multiplier' into region / delay / category / multiplier rows."""
    rows: list[dict] = []

    def walk(node):
        if isinstance(node, dict):
            if "multiplier" in node:
                cat = node.get("category")
                rows.append({
                    "region": str(node.get("region", "")),
                    "delay": node.get("delay", ""),
                    "category": str(cat.get("name") or cat.get("id")) if isinstance(cat, dict) else str(cat or ""),
                    "multiplier": node.get("multiplier"),
                })
            for v in node.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(js)
    rows.sort(key=lambda r: -(r["multiplier"] if isinstance(r["multiplier"], (int, float)) else 0))
    return rows


def norm_datasets(rows: list[dict], region: str) -> list[dict]:
    out = []
    for d in rows or []:
        if not isinstance(d, dict):
            continue
        cat = d.get("category")
        themes = d.get("themes") or []
        out.append({
            "region": region,
            "id": str(d.get("id", "")),
            "name": str(d.get("name", "")),
            "category": str(cat.get("name") or cat.get("id")) if isinstance(cat, dict) else str(cat or ""),
            "coverage": d.get("coverage"),
            "fields": d.get("fieldCount"),
            "alphas": d.get("alphaCount"),
            "themes": ", ".join(str(t.get("name") or t.get("id")) if isinstance(t, dict) else str(t)
                                for t in themes) if isinstance(themes, list) else str(themes),
        })
    return out


_THEME_PATTERNS = [
    re.compile(r"theme[^\"“”\n]{0,50}[\"“]([^\"”\n]{3,60})[\"”]", re.I),
    re.compile(r"[\"“]([^\"”\n]{3,60})[\"”]\s+theme", re.I),
    re.compile(r"theme\s+(?:for\s+[A-Za-z]+(?:\s+\d{4})?\s+)?(?:is|will be|:|-)\s*([A-Z][^.\n;,(]{2,60})", re.I),
    re.compile(r"\b((?:[A-Z][\w&/+-]*\s+){0,4}[A-Z][\w&/+-]*)\s+[Tt]heme\b"),
]
_NOT_THEME = {"power pool", "powerpool", "the", "this", "monthly", "new", "current", "pool", "next", "our"}


def detect_pp_theme(messages: list[dict]) -> dict:
    """Best guess at the current Power Pool theme from the newest announcement that mentions Power Pool."""
    for m in messages:
        blob = f"{m.get('title', '')}\n{m.get('text', '')}"
        if not re.search(r"power\s*pool", blob, re.I):
            continue
        for pat in _THEME_PATTERNS:
            for hit in pat.finditer(blob):
                cand = re.sub(r"\s+", " ", hit.group(1)).strip(" :-–—'\"")
                if cand.lower() in _NOT_THEME or re.fullmatch(r"(?i)(the\s+)?power\s*pool", cand):
                    continue
                cand = re.sub(r"(?i)^(the\s+)?power\s*pool\s+", "", cand).strip()
                if len(cand) >= 3:
                    return {"theme": cand, "title": m.get("title", ""), "date": m.get("date", ""), "how": "text"}
        return {"theme": "", "title": m.get("title", ""), "date": m.get("date", ""), "how": "announcement only"}
    return {"theme": "", "title": "", "date": "", "how": "no Power Pool announcement found"}


def fetch(client, regions: dict[str, str] | None = None, delay: int = 1, limit: int = 40) -> dict:
    """Read everything with the user's session. Each part fails on its own, so one bad endpoint doesn't stop it."""
    feed: dict = {"fetched": time.strftime("%Y-%m-%d %H:%M"), "errors": {}}
    js = client.messages(limit)
    if isinstance(js, dict) and js.get("_error"):
        feed["errors"]["messages"] = js["_error"]
    feed["messages"] = norm_messages(js)
    js = client.competitions()
    if isinstance(js, dict) and js.get("_error"):
        feed["errors"]["competitions"] = js["_error"]
    feed["competitions"] = norm_competitions(js)
    js = client.pyramid_multipliers()
    if isinstance(js, dict) and js.get("_error"):
        feed["errors"]["multipliers"] = js["_error"]
    feed["multipliers"] = norm_multipliers(js)
    sets: list[dict] = []
    for region, universe in (regions or FEED_REGIONS).items():
        try:
            sets += norm_datasets(client.datasets(region, universe, delay, theme=True), region)
        except Exception as e:  # noqa: BLE001
            feed["errors"][f"theme datasets {region}"] = str(e)[:200]
    feed["theme_datasets"] = sets
    feed["pp_theme"] = detect_pp_theme(feed["messages"])
    return feed


def save(feed: dict, path=None) -> None:
    store.kv_set(KV_KEY, feed, path=path)


def load(path=None) -> dict:
    return store.kv_get(KV_KEY, {}, path=path) or {}


def to_markdown(feed: dict) -> str:
    pp = feed.get("pp_theme") or {}
    lines = [f"# BRAIN feed ({feed.get('fetched', '?')})", ""]
    lines.append(f"**Power Pool theme (detected):** {pp.get('theme') or 'not found'}"
                 + (f", from \"{pp.get('title')}\" ({pp.get('date', '')[:10]})" if pp.get("title") else ""))
    if feed.get("errors"):
        lines += ["", "Errors: " + "; ".join(f"{k}: {v}" for k, v in feed["errors"].items())]
    lines += ["", "## Competitions", ""]
    for c in feed.get("competitions", []):
        lines.append(f"- {c['name'] or c['id']} [{c['status']}] {c['start']} to {c['end']}")
    lines += ["", "## Theme datasets", ""]
    for d in feed.get("theme_datasets", []):
        lines.append(f"- {d['region']} `{d['id']}` {d['name']} ({d['category']}) themes: {d['themes'] or '-'}")
    lines += ["", "## Pyramid multipliers (highest first)", ""]
    for r in feed.get("multipliers", [])[:40]:
        lines.append(f"- {r['region']} D{r['delay']} {r['category']}: {r['multiplier']}")
    lines += ["", "## Announcements (newest first)", ""]
    for m in feed.get("messages", [])[:25]:
        lines += [f"### {m['title']} ({m['date'][:10]})", "", m["text"][:1500], ""]
    return "\n".join(lines) + "\n"
