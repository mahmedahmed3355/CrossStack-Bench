#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone dedup: idempotent enqueue, atomic key reservation, TTL.
set -e
mkdir -p "$(dirname /app/taskq/keys.py)"
cat > /app/taskq/keys.py <<'SOLUTION_EOF'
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
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT id, enqueued_at FROM keys WHERE queue = ? AND key = ?", (queue, key)).fetchone()
        if row is not None and now - row[1] < settings.key_ttl_ms:
            db.execute("COMMIT")
            return row[0], True
        db.execute(
            "INSERT INTO keys (queue, key, id, enqueued_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (queue, key) DO UPDATE SET id = excluded.id, enqueued_at = excluded.enqueued_at",
            (queue, key, candidate_id, now))
        db.execute("COMMIT")
        return candidate_id, False
    finally:
        db.close()
SOLUTION_EOF
