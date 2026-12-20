"""v4.2: a weekly update window. During it, shared copies show a banner and don't start new sims
(running sims finish and save, so nothing is lost). The developer's own copy is never affected.

Two ways a window opens:
- Scheduled: every WEEKDAY from START_H for HOURS, in Africa/Nairobi time (UTC+3, no DST).
- Manual: update.json may carry {"maintenance": {"until": "<ISO time>", "msg": "..."}} for an off-schedule window.

The point is only to keep sims from starting while the developer pushes an update, not to lock anything:
every feature still works, and the window ends by itself.
"""
from __future__ import annotations

import datetime as dt

NAIROBI = dt.timezone(dt.timedelta(hours=3))
WEEKDAY = 6          # Sunday (Mon=0)
START_H = 20         # 8 PM Nairobi
HOURS = 3            # until 11 PM


def _now(now: dt.datetime | None = None) -> dt.datetime:
    return (now or dt.datetime.now(dt.timezone.utc)).astimezone(NAIROBI)


def scheduled(now: dt.datetime | None = None) -> tuple[bool, dt.datetime | None]:
    n = _now(now)
    if n.weekday() != WEEKDAY:
        return False, None
    start = n.replace(hour=START_H, minute=0, second=0, microsecond=0)
    end = start + dt.timedelta(hours=HOURS)
    return (start <= n < end), (end if start <= n < end else None)


def _parse(ts: str) -> dt.datetime | None:
    try:
        d = dt.datetime.fromisoformat(ts)
        return d if d.tzinfo else d.replace(tzinfo=NAIROBI)
    except (ValueError, TypeError):
        return None


def window(cfg: dict | None = None, now: dt.datetime | None = None) -> tuple[bool, str, str]:
    """(active, until_text, message). cfg is update.json's "maintenance" block, if any."""
    n = _now(now)
    end = None
    msg = ""
    if cfg:
        u = _parse(cfg.get("until", ""))
        if u and n < u:
            end, msg = u, cfg.get("msg", "")
    if end is None:
        active, end = scheduled(now)
        if not active:
            return False, "", ""
    until = end.astimezone(NAIROBI).strftime("%-I:%M %p") if hasattr(end, "astimezone") else ""
    if not msg:
        msg = (f"Dreams is updating the app. Back by {until}. "
               "Your sims and results are safe, and running sims finish first.")
    return True, until, msg
