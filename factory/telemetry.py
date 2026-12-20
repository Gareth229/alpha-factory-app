"""v4.1: anonymous "this copy is in use today" count, so the developer can see daily active copies.

Once a day per copy the app requests one counting URL on the developer's private GoatCounter site
(https://<code>.goatcounter.com, dashboard visible only to the developer's login). The request carries the
path "/active" and the app version. Nothing else: no BRAIN login, no alphas, no results, no name.
Users can switch it off on Setup ("Count me as an active user"). Empty GOATCOUNTER_CODE = off for everyone.
"""
from __future__ import annotations

import datetime as dt
import threading

import requests

from . import store

GOATCOUNTER_CODE = "dreams"        # the developer's GoatCounter site code, e.g. "alphafactory"
KV_KEY = "telemetry"           # {"on": bool, "last_day": "YYYY-MM-DD"}


def settings() -> dict:
    s = store.kv_get(KV_KEY, {}) or {}
    s.setdefault("on", True)
    return s


def set_on(on: bool) -> None:
    s = settings()
    s["on"] = bool(on)
    store.kv_set(KV_KEY, s)


def enabled() -> bool:
    return bool(GOATCOUNTER_CODE) and settings().get("on", True)


def ping_url(version: str) -> str:
    return (f"https://{GOATCOUNTER_CODE}.goatcounter.com/count?p=/active"
            f"&t=v{version}&r=app")


def due(today: str | None = None) -> bool:
    return enabled() and settings().get("last_day") != (today or dt.date.today().isoformat())


def ping_once_today(version: str) -> None:
    """Fire-and-forget; never raises, never blocks the page."""
    if not due():
        return
    s = settings()
    s["last_day"] = dt.date.today().isoformat()
    store.kv_set(KV_KEY, s)

    def _go():
        try:
            requests.get(ping_url(version), timeout=10,
                         headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AlphaFactory/" + version})
        except Exception:  # noqa: BLE001
            pass
    threading.Thread(target=_go, name="active-ping", daemon=True).start()
