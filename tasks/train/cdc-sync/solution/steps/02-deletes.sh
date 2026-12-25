#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone deletes: deletes remembered with their LSN, latest_lsn over rows and tombstones, compaction below the watermark only.
set -e

cat > /app/cdc/tombstones.py <<'PY'
"""Deletes, and remembering them."""

from cdc import store


def latest_lsn(conn, key: str):
    """The LSN of the newest change already applied to `key` (its row's or its tombstone's), or None."""
    found = store.get_row(conn, key)
    tomb = conn.execute("SELECT lsn FROM tombstones WHERE key = ?", (key,)).fetchone()
    known = [lsn for lsn in (found[1] if found else None, tomb[0] if tomb else None) if lsn is not None]
    return max(known) if known else None


def delete(conn, key: str, lsn: int) -> None:
    """Apply a delete of `key` at `lsn`: the row goes, and the delete is remembered so that older changes
    arriving late cannot bring the row back."""
    store.remove_row(conn, key)
    conn.execute("INSERT INTO tombstones (key, lsn) VALUES (?, ?) "
                 "ON CONFLICT (key) DO UPDATE SET lsn = max(lsn, excluded.lsn)", (key, lsn))


def compact(conn, watermark: int) -> int:
    """Forget the tombstones with an LSN below the watermark; return how many were forgotten."""
    return conn.execute("DELETE FROM tombstones WHERE lsn < ?", (watermark,)).rowcount
PY
