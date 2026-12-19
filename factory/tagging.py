"""Tag the app's alphas on BRAIN so they're easy to find there (Alphas page → Tag filter: "Alpha Factory").

Tags are merged, never replaced: BRAIN uses tags for things like Power Pool, so existing tags always stay.
"""
from __future__ import annotations

import threading
import time

from . import store

PLATFORM_TAG = "Alpha Factory"
KV_PROGRESS = "tag_backfill"


def merged_tags(existing, wanted: list[str]) -> list[str]:
    out = [t for t in (existing or []) if isinstance(t, str) and t]
    for t in wanted:
        if t and t not in out:
            out.append(t)
    return out


def tag_alpha(client, alpha_id: str, extra: list[str] | None = None) -> str:
    """Add the app tag (and any extra tags) to one alpha. Returns 'tagged', 'already' or an error text."""
    try:
        cur = client.get_alpha(alpha_id) or {}
    except Exception as e:  # noqa: BLE001
        return f"read failed: {e}"
    have = cur.get("tags") or []
    want = merged_tags(have, [PLATFORM_TAG] + list(extra or []))
    if want == list(have):
        return "already"
    ok = client.set_properties(alpha_id, tags=want)
    return "tagged" if ok else "rejected"


class Backfill:
    """Tag every alpha this app has simulated (no sims used). Runs once in the background."""

    def __init__(self):
        self.thread: threading.Thread | None = None

    def running(self) -> bool:
        return bool(self.thread and self.thread.is_alive())

    def start(self, client, db=None, pause: float = 0.25) -> bool:
        if self.running():
            return False
        rows = [r for r in store.list_alphas(["DONE"], limit=100000, path=db) if r.get("alpha_id")]

        def run():
            prog = {"total": len(rows), "done": 0, "tagged": 0, "already": 0, "failed": 0, "running": True,
                    "started": time.strftime("%Y-%m-%d %H:%M")}
            for r in rows:
                res = tag_alpha(client, r["alpha_id"], [r.get("batch")] if r.get("batch") else [])
                key = res if res in ("tagged", "already") else "failed"
                prog[key] += 1
                prog["done"] += 1
                if prog["done"] % 10 == 0 or prog["done"] == len(rows):
                    store.kv_set(KV_PROGRESS, prog, path=db)
                time.sleep(pause)
            prog["running"] = False
            prog["finished"] = time.strftime("%Y-%m-%d %H:%M")
            store.kv_set(KV_PROGRESS, prog, path=db)

        store.kv_set(KV_PROGRESS, {"total": len(rows), "done": 0, "running": True}, path=db)
        self.thread = threading.Thread(target=run, name="tag-backfill", daemon=True)
        self.thread.start()
        return True


BACKFILL = Backfill()
