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


SEEN_KEY = "ui_last_seen"       # v4.1: time of the last page interaction (any script run)
CONFIG_TOML = APP_DIR / ".streamlit" / "config.toml"


def mark_seen() -> None:
    try:
        store.kv_set(SEEN_KEY, time.time())
    except Exception:  # noqa: BLE001
        pass


def open_tabs() -> int:
    """Browser tabs connected right now (Streamlit internals; 0 if unknown)."""
    try:
        from streamlit.runtime import get_instance
        return int(get_instance()._session_mgr.num_active_sessions())
    except Exception:  # noqa: BLE001
        return 0


def recently_used(within: float = 600, now: float | None = None) -> bool:
    ts = store.kv_get(SEEN_KEY, 0) or 0
    return (now or time.time()) - float(ts) < within


def set_headless(on: bool, path=None) -> bool:
    """Flip [server] headless in .streamlit/config.toml. headless=true: Streamlit opens no browser tab on start."""
    path = path or CONFIG_TOML
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return False
    out, done, in_server = [], False, False
    for ln in lines:
        t = ln.strip()
        if t.startswith("["):
            if in_server and not done:
                out.append(f"headless = {'true' if on else 'false'}")
                done = True
            in_server = t == "[server]"
        if in_server and t.replace(" ", "").startswith("headless="):
            ln, done = f"headless = {'true' if on else 'false'}", True
        out.append(ln)
    if in_server and not done:
        out.append(f"headless = {'true' if on else 'false'}")
    path.write_text("\n".join(out) + "\n")
    return True


_RESTORE = r"""
import socket, sys, time, pathlib
p, port = pathlib.Path(sys.argv[1]), int(sys.argv[2])
time.sleep(8)
for _ in range(300):
    try:
        socket.create_connection(("127.0.0.1", port), 2).close(); time.sleep(5); break
    except OSError:
        time.sleep(2)
t = p.read_text()
p.write_text(t.replace("headless = true", "headless = false"))
"""


def _quiet_restart(port: int = 8501) -> None:
    """The relaunched app opens no new tab; a helper turns tab-opening back on once the new server is up,
    so the next manual start opens the browser as usual."""
    import subprocess
    import sys
    if not set_headless(True):
        return
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    try:
        subprocess.Popen([sys.executable, "-c", _RESTORE, str(CONFIG_TOML), str(port)], **kw)
    except Exception:  # noqa: BLE001
        set_headless(False)


def restart_now(resume: bool = False) -> None:
    """Exit with code 3 so start.bat / start.sh relaunch the app. resume=True: the runner was running, so the
    relaunched app starts it again by itself (in-flight sims resume from their saved BRAIN links, then the queue).

    v4.1: no new browser tab pops up when a tab is already open (it reconnects by itself) or when the runner
    doesn't need to resume. A tab opens only if sims must resume and no tab is open to run them."""
    if resume:
        try:
            store.kv_set(RESUME_KEY, time.time())
        except Exception:  # noqa: BLE001
            pass
    if open_tabs() > 0 or recently_used(180) or not resume:
        _quiet_restart()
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
                    for _ in range(120):          # v4.1: wait (up to 2 h) while someone is clicking around
                        if not recently_used(600):
                            break
                        time.sleep(60)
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
