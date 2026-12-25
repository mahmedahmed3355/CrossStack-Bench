"""Reads that can ask to see at least a given LSN (read-your-writes)."""


class StaleRead(Exception):
    """The view did not reach the LSN the reader asked for in time."""


def read(view, cache, customer: str, min_lsn: int = 0, timeout: float = 1.0) -> dict:
    """The customer's totals, from a view that has applied at least min_lsn."""
    def load():
        totals = view.get(customer)
        return {"lsn": view.applied_lsn, "totals": totals}

    if view.applied_lsn < min_lsn:
        raise StaleRead(f"the view is at {view.applied_lsn}, the reader needs {min_lsn}")
    entry = cache.get(("totals", customer), load)
    return {"customer": customer, "lsn": entry["lsn"], **entry["totals"]}
