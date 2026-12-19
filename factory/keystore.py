"""Secrets storage that also works on a headless cloud server.

On Windows/Mac the app keeps passwords and keys in the system keyring (Windows Credential Manager, Keychain).
A Linux server has no keyring, so there the app uses a file in the data folder that only the app's own user
can read (chmod 600). Activated with ALPHA_FACTORY_SERVER=1 or when the system keyring isn't usable.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import keyring
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

from .config import DATA_DIR

_lock = threading.Lock()


class FileKeyring(KeyringBackend):
    priority = 1

    def __init__(self, path: Path | None = None):
        super().__init__()
        self.path = Path(path or DATA_DIR / "secrets.json")

    def _read(self) -> dict:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def get_password(self, service, username):
        with _lock:
            return self._read().get(service, {}).get(username)

    def set_password(self, service, username, password):
        with _lock:
            d = self._read()
            d.setdefault(service, {})[username] = password
            self._write(d)

    def delete_password(self, service, username):
        with _lock:
            d = self._read()
            if username not in d.get(service, {}):
                raise PasswordDeleteError("not found")
            del d[service][username]
            self._write(d)


def server_mode() -> bool:
    return os.environ.get("ALPHA_FACTORY_SERVER") == "1"


def system_keyring_works() -> bool:
    try:
        keyring.get_password("alpha-factory-probe", "probe")
        return True
    except Exception:  # noqa: BLE001  (NoKeyringError, DBus errors on headless Linux)
        return False


_chosen: str | None = None


def ensure_backend(path: Path | None = None) -> str:
    """Switch to the file store on servers (once per process). Returns the backend's name."""
    global _chosen
    if _chosen and path is None:
        return _chosen
    if server_mode() or not system_keyring_works():
        keyring.set_keyring(FileKeyring(path))
        _chosen = "file"
    else:
        _chosen = "system"
    return _chosen
