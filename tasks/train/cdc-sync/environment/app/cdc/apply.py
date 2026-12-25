"""Applying a batch of change events to the replica."""

from cdc import store, tombstones


def apply_events(conn, events: list[dict]) -> dict:
    """Apply one batch (see docs/SPEC.md, Applying) inside the caller's transaction; return the counts."""
    counts = {"inserted": 0, "updated": 0, "deleted": 0, "skipped": 0}
    for event in events:
        key, lsn = event["key"], event["lsn"]
        latest = tombstones.latest_lsn(conn, key)
        if latest is not None and lsn < latest:
            counts["skipped"] += 1
            continue
        if event["op"] == "delete":
            tombstones.delete(conn, key, lsn)
            counts["deleted"] += 1
        else:
            store.put_row(conn, key, event["row"], lsn)
            counts["inserted" if event["op"] == "insert" else "updated"] += 1
    return counts
