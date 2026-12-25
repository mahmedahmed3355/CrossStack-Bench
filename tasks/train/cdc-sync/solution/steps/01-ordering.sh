#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone ordering: the batch in LSN order, and an event applied only when it is newer than everything applied to its key.
set -e

cat > /app/cdc/apply.py <<'PY'
"""Applying a batch of change events to the replica."""

from cdc import store, tombstones


def apply_events(conn, events: list[dict]) -> dict:
    """Apply one batch (see docs/SPEC.md, Applying) inside the caller's transaction; return the counts."""
    counts = {"inserted": 0, "updated": 0, "deleted": 0, "skipped": 0}
    for event in sorted(events, key=lambda e: e["lsn"]):        # stable: equal LSNs keep their order
        key, lsn = event["key"], event["lsn"]
        latest = tombstones.latest_lsn(conn, key)
        if latest is not None and lsn <= latest:
            counts["skipped"] += 1                              # a duplicate, or older than what is there
            continue
        if event["op"] == "delete":
            tombstones.delete(conn, key, lsn)
            counts["deleted"] += 1
        else:
            store.put_row(conn, key, event["row"], lsn)
            counts["inserted" if event["op"] == "insert" else "updated"] += 1
    return counts
PY
