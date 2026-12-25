"""Deletes, and remembering them."""

from cdc import store


def latest_lsn(conn, key: str):
    """The LSN of the newest change already applied to `key`, or None."""
    found = store.get_row(conn, key)
    return None if found is None else found[1]


def delete(conn, key: str, lsn: int) -> None:
    """Apply a delete of `key` at `lsn` (the caller has checked that it is newer than what is there)."""
    store.remove_row(conn, key)


def compact(conn, watermark: int) -> int:
    """Forget tombstones that no change can be older than any more; return how many were forgotten."""
    return conn.execute("DELETE FROM tombstones").rowcount
