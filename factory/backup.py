"""Move your work between machines (laptop -> cloud server): one zip with the history database and caches.

Passwords and keys are NOT included; sign in again on the new machine.
"""
from __future__ import annotations

import io
import shutil
import sqlite3
import tempfile
import time
import zipfile
from pathlib import Path

from .config import DATA_DIR

SKIP_TOP = {"backup", "secrets.json"}
DB_NAME = "factory.sqlite3"


def make_backup(data_dir: Path = DATA_DIR) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(data_dir.rglob("*")):
            rel = p.relative_to(data_dir)
            if p.is_dir() or rel.parts[0] in SKIP_TOP or p.suffix in (".tmp", ".lock") or p.name.endswith("-wal") \
                    or p.name.endswith("-shm") or p.name.endswith("-journal"):
                continue
            if rel.as_posix() == DB_NAME:      # consistent copy even while the runner writes
                with tempfile.TemporaryDirectory() as td:
                    tmp = Path(td) / DB_NAME
                    src = sqlite3.connect(str(p))
                    dst = sqlite3.connect(str(tmp))
                    with dst:
                        src.backup(dst)
                    src.close()
                    dst.close()
                    z.write(tmp, DB_NAME)
                continue
            z.write(p, rel.as_posix())
    return buf.getvalue()


def restore_backup(blob: bytes, data_dir: Path = DATA_DIR) -> str:
    """Replace this machine's data with a backup. The current data is kept in data/backup/pre-restore-<time>."""
    zf = zipfile.ZipFile(io.BytesIO(blob))
    names = zf.namelist()
    if DB_NAME not in names:
        raise ValueError("This isn't an Alpha Factory backup (no factory.sqlite3 inside).")
    for n in names:
        if n.startswith("/") or ".." in Path(n).parts:
            raise ValueError("Unsafe path in backup.")
    keep = data_dir / "backup" / f"pre-restore-{time.strftime('%Y%m%d-%H%M%S')}"
    keep.mkdir(parents=True, exist_ok=True)
    for p in list(data_dir.iterdir()):
        if p.name in SKIP_TOP:
            continue
        shutil.move(str(p), str(keep / p.name))
    zf.extractall(data_dir)
    return f"Restored {len(names)} files. Your previous data is in {keep}."
