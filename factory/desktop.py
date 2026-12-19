"""Desktop app: an 'Alpha Factory' icon on the Windows desktop and Start menu.

The icon runs launch.bat, which starts the engine minimised (if it isn't running) and opens the app in its own
Edge/Chrome app window, so it looks and behaves like a desktop program instead of a browser tab.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from . import store
from .config import APP_DIR

KV_KEY = "desktop_shortcut"
NAME = "Alpha Factory"

_PS = r"""
$ErrorActionPreference = 'Stop'
$app = $env:AF_APP_DIR
$sh = New-Object -ComObject WScript.Shell
$made = @()
foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
  if (-not $dir) { continue }
  $p = Join-Path $dir ($env:AF_NAME + '.lnk')
  $l = $sh.CreateShortcut($p)
  $l.TargetPath = Join-Path $app 'launch.bat'
  $l.WorkingDirectory = $app
  $l.IconLocation = (Join-Path $app 'assets\alpha-factory.ico') + ',0'
  $l.WindowStyle = 7
  $l.Description = 'Streamlit Alpha Factory'
  $l.Save()
  $made += $p
}
$made -join "`n"
"""


def supported() -> bool:
    return sys.platform.startswith("win")


def create_shortcuts(app_dir: Path = APP_DIR) -> list[str]:
    """Create/refresh the desktop and Start-menu icons. Returns the shortcut paths."""
    if not supported():
        raise RuntimeError("Desktop icons are made on Windows only. On Mac/Linux start the app with start.sh.")
    env = dict(os.environ, AF_APP_DIR=str(Path(app_dir).resolve()), AF_NAME=NAME)
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", _PS],
                       capture_output=True, text=True, env=env, timeout=60,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "PowerShell failed").strip()[:300])
    paths = [p.strip() for p in r.stdout.splitlines() if p.strip()]
    store.kv_set(KV_KEY, {"paths": paths, "app_dir": str(app_dir)})
    return paths


def status() -> dict:
    return store.kv_get(KV_KEY, {}) or {}


def ensure_once(app_dir: Path = APP_DIR) -> None:
    """Called at startup: make the icon the first time (or after the app folder moved). Never raises."""
    if not supported():
        return
    s = status()
    if s.get("app_dir") == str(app_dir) and all(Path(p).exists() for p in s.get("paths", [])) and s.get("paths"):
        return
    try:
        create_shortcuts(app_dir)
    except Exception as e:  # noqa: BLE001
        store.log(f"Couldn't create the desktop icon: {e}", "WARN")
