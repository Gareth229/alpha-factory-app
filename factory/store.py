"""SQLite store: queue, results, field catalogue, run log, key-value cache.

One file (data/factory.sqlite3). Every call opens its own short connection so
the background worker thread and the UI never share a cursor.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterable

from .config import DB_PATH

_LOCK = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS alphas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tag TEXT,
    batch TEXT,
    expression TEXT NOT NULL,
    settings TEXT NOT NULL,
    hash TEXT NOT NULL UNIQUE,
    mechanism TEXT,
    rationale TEXT,
    sign_note TEXT,
    source TEXT,
    twin_of INTEGER,
    status TEXT NOT NULL DEFAULT 'QUEUED',
    sim_url TEXT,
    progress REAL,
    alpha_id TEXT,
    metrics TEXT,
    checks TEXT,
    two_year_sharpe REAL,
    error TEXT,
    candidate INTEGER DEFAULT 0,
    submitted INTEGER DEFAULT 0,
    notes TEXT,
    kind TEXT DEFAULT 'REGULAR',
    selection TEXT,
    labels TEXT,
    created_at REAL,
    updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_alphas_status ON alphas(status);
CREATE INDEX IF NOT EXISTS idx_alphas_batch ON alphas(batch);
CREATE TABLE IF NOT EXISTS fields (
    region TEXT, universe TEXT, delay INTEGER, id TEXT, dataset_id TEXT, type TEXT,
    coverage REAL, alpha_count INTEGER, user_count INTEGER, description TEXT,
    PRIMARY KEY (region, universe, delay, id)
);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT, updated_at REAL);
CREATE TABLE IF NOT EXISTS library (id TEXT PRIMARY KEY, type TEXT, status TEXT, region TEXT,
                                    date_submitted TEXT, data TEXT, pulled_at REAL);
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, level TEXT, msg TEXT);
CREATE TABLE IF NOT EXISTS submissions (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, alpha_id TEXT,
                                        region TEXT, result TEXT);
"""

STATUSES = ["QUEUED", "RUNNING", "DONE", "ERROR", "CANCELLED"]


@contextmanager
def connect(path=None):
    with _LOCK:
        con = sqlite3.connect(str(path or DB_PATH), timeout=30)
        con.row_factory = sqlite3.Row
        try:
            con.execute("PRAGMA journal_mode=WAL")
            yield con
            con.commit()
        finally:
            con.close()


# Columns added after v2.0; old databases get them on start-up.
MIGRATIONS = {"kind": "TEXT DEFAULT 'REGULAR'", "selection": "TEXT", "labels": "TEXT"}


def init_db(path=None) -> None:
    with connect(path) as con:
        con.executescript(SCHEMA)
        have = {r[1] for r in con.execute("PRAGMA table_info(alphas)")}
        for col, decl in MIGRATIONS.items():
            if col not in have:
                con.execute(f"ALTER TABLE alphas ADD COLUMN {col} {decl}")
        # Crash recovery: anything RUNNING without a sim URL never reached BRAIN.
        con.execute("UPDATE alphas SET status='QUEUED' WHERE status='RUNNING' AND (sim_url IS NULL OR sim_url='')")


# ---------------------------------------------------------------------------
# hashing / dedupe
# ---------------------------------------------------------------------------
def normalize_expression(expr: str) -> str:
    return re.sub(r"\s+", "", expr or "")


def alpha_hash(expression: str, settings: dict, kind: str = "REGULAR", selection: str = "") -> str:
    """REGULAR hashes are unchanged from v2.0 so old rows still dedupe. SUPER: expression is the combo."""
    sett = {k: settings[k] for k in sorted(settings)}
    if (kind or "REGULAR").upper() == "SUPER":
        payload = {"type": "SUPER", "settings": sett, "combo": normalize_expression(expression),
                   "selection": normalize_expression(selection)}
    else:
        payload = {"type": "REGULAR", "settings": sett, "regular": normalize_expression(expression)}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def known_hashes(path=None) -> set[str]:
    """Hashes of alphas already queued, running or simulated (ERROR/CANCELLED rows can be re-queued)."""
    with connect(path) as con:
        return {r[0] for r in con.execute(
            "SELECT hash FROM alphas WHERE status NOT IN ('ERROR', 'CANCELLED')")}


# ---------------------------------------------------------------------------
# alphas
# ---------------------------------------------------------------------------
def _row(r: sqlite3.Row | None) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    for k in ("settings", "metrics", "checks"):
        if d.get(k):
            try:
                d[k] = json.loads(d[k])
            except (TypeError, ValueError):
                pass
    return d


def add_alpha(expression: str, settings: dict, *, tag: str = "", batch: str = "", mechanism: str = "",
              rationale: str = "", sign_note: str = "", source: str = "manual", twin_of: int | None = None,
              kind: str = "REGULAR", selection: str = "", labels: str = "", path=None) -> tuple[int | None, bool]:
    """Insert into the queue. Returns (row id, created). created=False means duplicate (hash cache hit).
    kind='SUPER' makes a SuperAlpha: expression holds the combo, selection the selection."""
    kind = (kind or "REGULAR").upper()
    h = alpha_hash(expression, settings, kind, selection)
    now = time.time()
    with connect(path) as con:
        existing = con.execute("SELECT id, status FROM alphas WHERE hash=?", (h,)).fetchone()
        if existing and existing["status"] in ("ERROR", "CANCELLED"):
            # never produced a result, so re-queueing spends nothing twice
            con.execute("""UPDATE alphas SET status='QUEUED', error=NULL, sim_url=NULL, progress=0, tag=?, batch=?,
                           mechanism=?, rationale=?, sign_note=?, updated_at=? WHERE id=?""",
                        (tag, batch, mechanism, rationale, sign_note, now, existing["id"]))
            return existing["id"], True
        if existing:
            return existing["id"], False
        cur = con.execute(
            """INSERT INTO alphas (tag, batch, expression, settings, hash, mechanism, rationale, sign_note,
                                   source, twin_of, kind, selection, labels, status, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'QUEUED',?,?)""",
            (tag, batch, expression.strip(), json.dumps(settings), h, mechanism, rationale, sign_note,
             source, twin_of, kind, (selection or "").strip() or None, clean_labels(labels) or None, now, now))
        return cur.lastrowid, True


def update_alpha(row_id: int, path=None, **fields: Any) -> None:
    if not fields:
        return
    for k in ("settings", "metrics", "checks"):
        if k in fields and not isinstance(fields[k], str) and fields[k] is not None:
            fields[k] = json.dumps(fields[k])
    fields["updated_at"] = time.time()
    cols = ", ".join(f"{k}=?" for k in fields)
    with connect(path) as con:
        con.execute(f"UPDATE alphas SET {cols} WHERE id=?", (*fields.values(), row_id))


def get_alpha(row_id: int, path=None) -> dict | None:
    with connect(path) as con:
        return _row(con.execute("SELECT * FROM alphas WHERE id=?", (row_id,)).fetchone())


def find_by_alpha_id(alpha_id: str, path=None) -> dict | None:
    with connect(path) as con:
        return _row(con.execute("SELECT * FROM alphas WHERE alpha_id=?", (alpha_id,)).fetchone())


def list_alphas(status: Iterable[str] | None = None, batch: str | None = None, limit: int = 5000,
                path=None, kind: str | None = None) -> list[dict]:
    q, args = "SELECT * FROM alphas WHERE 1=1", []
    if kind:
        q += " AND COALESCE(kind, 'REGULAR')=?"
        args.append(kind.upper())
    if status:
        status = list(status)
        q += f" AND status IN ({','.join('?' * len(status))})"
        args += status
    if batch:
        q += " AND batch=?"
        args.append(batch)
    q += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    with connect(path) as con:
        return [_row(r) for r in con.execute(q, args).fetchall()]


def list_batches(path=None) -> list[str]:
    with connect(path) as con:
        return [r[0] for r in con.execute(
            "SELECT batch FROM alphas WHERE batch IS NOT NULL AND batch!='' GROUP BY batch ORDER BY MAX(id) DESC")]


def counts(path=None) -> dict[str, int]:
    with connect(path) as con:
        return {r[0]: r[1] for r in con.execute("SELECT status, COUNT(*) FROM alphas GROUP BY status")}


def delete_alphas(row_ids: list[int], path=None) -> None:
    if not row_ids:
        return
    with connect(path) as con:
        con.execute(f"DELETE FROM alphas WHERE id IN ({','.join('?' * len(row_ids))}) AND status!='RUNNING'",
                    row_ids)


def requeue(row_ids: list[int], path=None) -> None:
    """Put errored/cancelled rows back in the queue (does not re-sim DONE rows)."""
    if not row_ids:
        return
    with connect(path) as con:
        con.execute(f"""UPDATE alphas SET status='QUEUED', sim_url=NULL, error=NULL, progress=NULL
                        WHERE id IN ({','.join('?' * len(row_ids))}) AND status IN ('ERROR','CANCELLED')""",
                    row_ids)


# ---------------------------------------------------------------------------
# labels (organising): comma-separated, lower-case, stored on the row
# ---------------------------------------------------------------------------
def clean_labels(labels: str | Iterable[str] | None) -> str:
    if not labels:
        return ""
    items = labels.split(",") if isinstance(labels, str) else list(labels)
    out: list[str] = []
    for x in items:
        t = re.sub(r"\s+", "-", str(x).strip().lower())[:40]
        if t and t not in out:
            out.append(t)
    return ",".join(out)


def row_labels(row: dict) -> list[str]:
    return [x for x in (row.get("labels") or "").split(",") if x]


def edit_labels(row_ids: list[int], add: Iterable[str] = (), remove: Iterable[str] = (), path=None) -> int:
    add, remove = clean_labels(list(add)).split(","), set(clean_labels(list(remove)).split(","))
    n = 0
    for rid in row_ids:
        row = get_alpha(rid, path=path)
        if not row:
            continue
        cur = [x for x in row_labels(row) if x not in remove] + [a for a in add if a]
        new = clean_labels(cur)
        if new != (row.get("labels") or ""):
            update_alpha(rid, labels=new or None, path=path)
            n += 1
    return n


def all_labels(path=None) -> list[str]:
    with connect(path) as con:
        vals = [r[0] for r in con.execute("SELECT labels FROM alphas WHERE labels IS NOT NULL AND labels!=''")]
    return sorted({x for v in vals for x in v.split(",") if x})


# ---------------------------------------------------------------------------
# library: the account's submitted alphas as pulled from BRAIN (flattened rows, see library.py)
# ---------------------------------------------------------------------------
def upsert_library(rows: list[dict], path=None) -> int:
    now = time.time()
    with connect(path) as con:
        for r in rows:
            con.execute("INSERT OR REPLACE INTO library (id, type, status, region, date_submitted, data, pulled_at) "
                        "VALUES (?,?,?,?,?,?,?)", (r["id"], r.get("type"), r.get("status"), r.get("region"),
                                                  r.get("date_submitted"), json.dumps(r, default=str), now))
    return len(rows)


def get_library(kind: str | None = None, path=None) -> list[dict]:
    q, args = "SELECT data FROM library", []
    if kind:
        q += " WHERE type=?"
        args.append(kind.upper())
    with connect(path) as con:
        out = [json.loads(r[0]) for r in con.execute(q + " ORDER BY date_submitted DESC", args)]
    return out


# ---------------------------------------------------------------------------
# fields
# ---------------------------------------------------------------------------
def upsert_fields(region: str, universe: str, delay: int, rows: list[dict], path=None) -> int:
    with connect(path) as con:
        for f in rows:
            con.execute(
                """INSERT OR REPLACE INTO fields (region, universe, delay, id, dataset_id, type, coverage,
                                                  alpha_count, user_count, description)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (region, universe, int(delay), f["id"], f.get("dataset_id", ""), (f.get("type") or "").upper(),
                 f.get("coverage"), f.get("alpha_count"), f.get("user_count"), f.get("description", "")))
    return len(rows)


def get_fields(region: str | None = None, dataset_id: str | None = None, path=None) -> list[dict]:
    q, args = "SELECT * FROM fields WHERE 1=1", []
    if region:
        q += " AND region=?"
        args.append(region)
    if dataset_id:
        q += " AND dataset_id=?"
        args.append(dataset_id)
    with connect(path) as con:
        return [dict(r) for r in con.execute(q + " ORDER BY id", args)]


def field_index(region: str | None = None, path=None) -> dict[str, dict]:
    return {f["id"]: f for f in get_fields(region, path=path)}


# ---------------------------------------------------------------------------
# kv + events + submissions
# ---------------------------------------------------------------------------
def kv_set(key: str, value: Any, path=None) -> None:
    with connect(path) as con:
        con.execute("INSERT OR REPLACE INTO kv (key, value, updated_at) VALUES (?,?,?)",
                    (key, json.dumps(value, default=str), time.time()))


def kv_get(key: str, default: Any = None, path=None) -> Any:
    with connect(path) as con:
        r = con.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    if r is None:
        return default
    try:
        return json.loads(r[0])
    except (TypeError, ValueError):
        return default


def log(msg: str, level: str = "INFO", path=None) -> None:
    with connect(path) as con:
        con.execute("INSERT INTO events (ts, level, msg) VALUES (?,?,?)", (time.time(), level, msg))


def recent_events(n: int = 200, path=None) -> list[dict]:
    with connect(path) as con:
        return [dict(r) for r in con.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (n,))]


def record_submission(alpha_id: str, region: str, result: str, path=None) -> None:
    with connect(path) as con:
        con.execute("INSERT INTO submissions (ts, alpha_id, region, result) VALUES (?,?,?,?)",
                    (time.time(), alpha_id, region, result))


def submissions_since(ts: float, path=None) -> list[dict]:
    with connect(path) as con:
        return [dict(r) for r in con.execute("SELECT * FROM submissions WHERE ts>=? ORDER BY ts", (ts,))]

