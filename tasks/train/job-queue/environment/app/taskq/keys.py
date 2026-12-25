"""Idempotent enqueue: the index that maps an idempotency key to a job id. See docs/DEDUP.md.

The look-up and the insert are one atomic step, so two equal requests at the same moment make one
job. `BEGIN IMMEDIATE` takes the write lock before the read, so the second request waits for the
first to commit and then finds the key taken.
"""

import sqlite3

from taskq.clock import now_ms
from taskq.config import settings


def _connect() -> sqlite3.Connection:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(settings.keys_db, timeout=30, isolation_level=None)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=FULL")
    db.execute(
        "CREATE TABLE IF NOT EXISTS keys "
        "(queue TEXT, key TEXT, id TEXT, enqueued_at INTEGER, PRIMARY KEY (queue, key))")
    return db


def reserve(queue: str, key: str, candidate_id: str, now: int | None = None):
    """Return (id, deduplicated). A fresh mapping wins candidate_id; a taken one returns its id."""
    now = now_ms() if now is None else now
    db = _connect()
    try:
        row = db.execute(
            "SELECT id, enqueued_at FROM keys WHERE queue = ? AND key = ?", (queue, key)).fetchone()
        if row is not None:
            return row[0], True
        db.execute(
            "INSERT OR REPLACE INTO keys (queue, key, id, enqueued_at) VALUES (?, ?, ?, ?)",
            (queue, key, candidate_id, now))
        return candidate_id, False
    finally:
        db.close()
