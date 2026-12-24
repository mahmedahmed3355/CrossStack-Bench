"""Changing the sales data."""

import csv
import fcntl
import os

from reports.config import DATA_DIR, REGIONS
from reports.invalidation import invalidate

FIELDS = ["id", "month", "product", "channel", "units", "cents"]


def update_sales(region: str, sales: list[dict]) -> None:
    """Add sales to a region. A sale with a known id replaces the old one."""
    if region not in REGIONS:
        raise ValueError(f"no such region: {region!r}")
    invalidate(region)
    path = DATA_DIR / f"{region}.csv"
    with open(DATA_DIR / f".{region}.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with open(path, newline="") as f:
            rows = {row["id"]: row for row in csv.DictReader(f)}
        for sale in sales:
            rows[sale["id"]] = {field: sale[field] for field in FIELDS}
        temporary = path.with_suffix(".tmp")
        with open(temporary, "w", newline="") as f:
            writer = csv.DictWriter(f, FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows.values())
        os.replace(temporary, path)
