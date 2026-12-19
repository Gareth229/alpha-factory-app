"""Self-updating copies.

Two update sources:
- PublicRepo: a public, code-only GitHub repo. Read without any token (raw.githubusercontent.com for the version,
  codeload.github.com for the zip). Shared copies use this, so they update without anyone sending a file.
- GitHubRepo (factory.sync): the owner's private mailbox repo, read with his token.

AutoUpdater checks every few hours. When a newer version exists and auto-update is on, it downloads it with
apply_update() and restarts the app (exit code 3, which start.bat turns into a relaunch). If the runner is busy it
asks the runner to stop at its next safe point (after the running sims' BRAIN links are saved), so no sim is lost.
"""
from __future__ import annotations

import json
import os
import threading
import time

import requests

from . import store
from .config import APP_DIR

KV_KEY = "auto_update"          # {"on": bool, "last_check": ts, "latest": "x.y.z", "error": str}
CHECK_EVERY = 15 * 60            # v3.7.2: was 6 h; the user doesn't want to press Update
FIRST_CHECK_AFTER = 60
WAKE = threading.Event()        # nudge(): check now instead of waiting for the next interval
RESTART = threading.Event()     # the runner exits at its next safe point when this is set


def _vt(v: str) -> tuple:
    out = []
    for p in (v or "0").split("."):
        digits = "".join(ch for ch in p if ch.isdigit())
        out.append(int(digits or 0))
    return tuple(out)


def is_newer(remote: str | None, local: str) -> bool:
    return bool(remote) and _vt(remote) > _vt(local)


class PublicRepo:
    """Read-only access to a public GitHub repo, no token. Same get_file/zipball interface as GitHubRepo."""

    def __init__(self, repo: str, branch: str = "main"):
        self.repo, self.branch = repo.strip().strip("/"), branch
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": "alpha-factory-updater"})

    def get_file(self, path: str):
        r = self.s.get(f"https://raw.githubusercontent.com/{self.repo}/{self.branch}/{path}", timeout=30)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.content, ""

    def zipball(self) -> bytes:
        r = self.s.get(f"https://codeload.github.com/{self.repo}/zip/refs/heads/{self.branch}", timeout=120)
        r.raise_for_status()
        return r.content


def update_config() -> dict:
    try:
        return json.loads((APP_DIR / "update.json").read_text()) or {}
    except (OSError, ValueError):
        return {}


def source(private_repo=None):
    """The owner's private repo when he has a token for it, else the public code-only repo, else None."""
    if private_repo is not None:
        return private_repo
    cfg = update_config()
    pub = (cfg.get("public_repo") or "").strip()
    return PublicRepo(pub, cfg.get("public_branch", "main")) if pub else None


def settings(path=None) -> dict:
    s = store.kv_get(KV_KEY, {}, path=path) or {}
    s.setdefault("on", True)
    return s


def set_on(on: bool, path=None) -> None:
    s = settings(path)
    s["on"] = bool(on)
    store.kv_set(KV_KEY, s, path=path)


RESUME_KEY = "resume_runner"    # set before an update restart when the runner was running
RESUME_WITHIN = 3 * 3600        # a flag older than this is ignored (the app was closed for a long time)


def restart_now(resume: bool = False) -> None:
    """Exit with code 3 so start.bat / start.sh relaunch the app. resume=True: the runner was running, so the
    relaunched app starts it again by itself (in-flight sims resume from their saved BRAIN links, then the queue)."""
    if resume:
        try:
            store.kv_set(RESUME_KEY, time.time())
        except Exception:  # noqa: BLE001
            pass
    os._exit(3)


def take_resume_flag(now: float | None = None, path=None) -> bool:
    """True once after an update restart that interrupted a running runner; clears the flag.

    Also True when sims were left RUNNING and an update was installed in the last 30 minutes: versions before
    3.7.4 restarted without setting the flag, so the first update into 3.7.4 is caught this way."""
    now = now or time.time()
    ts = store.kv_get(RESUME_KEY, 0, path=path) or 0
    if ts:
        store.kv_set(RESUME_KEY, 0, path=path)
        if now - float(ts) < RESUME_WITHIN:
            return True
    try:
        if not store.list_alphas(["RUNNING"], path=path):
            return False
        with store.connect(path) as con:
            hit = con.execute("SELECT 1 FROM events WHERE ts > ? AND (msg LIKE 'Auto-update to %' "
                              "OR msg LIKE 'Restarting to finish an app update%') LIMIT 1", (now - 1800,)).fetchone()
        return bool(hit)
    except Exception:  # noqa: BLE001
        return False


class AutoUpdater:
    def __init__(self):
        self._thread: threading.Thread | None = None

    def start(self, get_source, current_version: str, worker_alive=lambda: False) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, args=(get_source, current_version, worker_alive),
                                        name="auto-update", daemon=True)
        self._thread.start()

    def check(self, get_source, current_version: str) -> str | None:
        """One check; returns the newer version or None. Records the result in kv."""
        from .sync import remote_version
        s = settings()
        src = get_source()
        if src is None:
            s.update(last_check=time.time(), error="No update source set.")
            store.kv_set(KV_KEY, s)
            return None
        try:
            rv = remote_version(src)
            s.update(last_check=time.time(), latest=rv or "", error="")
        except Exception as e:  # noqa: BLE001  (offline, GitHub down)
            s.update(last_check=time.time(), error=str(e)[:200])
            rv = None
        store.kv_set(KV_KEY, s)
        return rv if is_newer(rv, current_version) else None

    def _run(self, get_source, current_version, worker_alive) -> None:
        time.sleep(FIRST_CHECK_AFTER)
        while True:
            try:
                newer = self.check(get_source, current_version)
                if newer and settings().get("on", True):
                    self.install(get_source(), newer, worker_alive)
            except Exception as e:  # noqa: BLE001
                store.log(f"Auto-update check failed: {e}", "WARN")
            WAKE.wait(CHECK_EVERY)
            WAKE.clear()

    def install(self, src, version: str, worker_alive) -> None:
        from .sync import apply_update
        was_running = bool(worker_alive())
        msg = apply_update(src)
        store.log(f"Auto-update to {version}: {msg} Restarting.", "INFO")
        if worker_alive():
            RESTART.set()               # the runner restarts the app at its next safe point
            for _ in range(600):        # if the runner finishes meanwhile, restart ourselves
                time.sleep(2)
                if not worker_alive():
                    break
        restart_now(resume=was_running)


AUTO = AutoUpdater()


def nudge() -> None:
    """Ask the background updater to check right away (e.g. after the Claude link sees new commits)."""
    WAKE.set()
