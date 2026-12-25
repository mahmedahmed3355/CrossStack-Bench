#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone checkpoint: the position kept in the replica and committed with each batch's rows and stats.
set -e

cat > /app/cdc/sync.py <<'PY'
"""Following the stream: batches, checkpoints and restarts."""

import json

from cdc import store, stream
from cdc.apply import apply_events


def _position(conn):
    """How far the stream has been applied: kept in the replica itself, so it commits with the batch."""
    found = conn.execute("SELECT value FROM meta WHERE name = 'position'").fetchone()
    return tuple(json.loads(found[0])) if found else (0, 0)


def run(source: str, db_path: str, batch_size: int = 50) -> int:
    """Apply every event of the stream that was not applied yet, in batches; return how many events were read."""
    conn = store.connect(db_path)
    batch, last, read = [], None, 0

    def flush():
        counts = apply_events(conn, batch)
        for name, amount in counts.items():
            store.add_stat(conn, name, amount)
        conn.execute("INSERT INTO meta (name, value) VALUES ('position', ?) "
                     "ON CONFLICT (name) DO UPDATE SET value = excluded.value",
                     (json.dumps(list(stream.next_position(last))),))
        conn.commit()                       # rows, tombstones, stats and position: all or nothing
        batch.clear()

    try:
        for position, event in stream.read(source, _position(conn)):
            batch.append(event)
            last = position
            read += 1
            if len(batch) >= batch_size:
                flush()
        if batch:
            flush()
    finally:
        conn.close()
    return read
PY
