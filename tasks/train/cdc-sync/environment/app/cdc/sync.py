"""Following the stream: batches, checkpoints and restarts."""

import json
import os

from cdc import store, stream
from cdc.apply import apply_events


def _load_offset(db_path):
    try:
        with open(db_path + ".offset") as f:
            return tuple(json.load(f))
    except FileNotFoundError:
        return (0, 0)


def _save_offset(db_path, position):
    with open(db_path + ".offset", "w") as f:
        json.dump(list(position), f)


def run(source: str, db_path: str, batch_size: int = 50) -> int:
    """Apply every event of the stream that was not applied yet, in batches; return how many events were read."""
    conn = store.connect(db_path)
    start = _load_offset(db_path)
    batch, last, read, batches = [], None, 0, 0

    def flush():
        nonlocal batches
        counts = apply_events(conn, batch)
        for name, amount in counts.items():
            store.add_stat(conn, name, amount)
        conn.commit()
        batches += 1
        if batches % 5 == 0:                 # writing the offset is slow; every few batches is enough
            _save_offset(db_path, stream.next_position(last))
        batch.clear()

    for position, event in stream.read(source, start):
        batch.append(event)
        last = position
        read += 1
        if len(batch) >= batch_size:
            flush()
    if batch:
        flush()
    if last is not None:
        _save_offset(db_path, stream.next_position(last))
    conn.close()
    return read
