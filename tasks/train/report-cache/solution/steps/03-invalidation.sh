#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone invalidation: versions in Redis, raised after the sales changed.
set -e

cat > /app/reports/invalidation.py <<'EOF'
"""Versions of the sales data. The version is a part of every cache key."""

from reports.config import REGIONS
from reports.store import client


def _name(region: str) -> str:
    return f"sales-version:{region}"


def tag(region: str) -> str:
    """The part of a cache key that changes when the reports of a region are out of date."""
    regions = REGIONS if region == "all" else (region,)
    return "v" + ".".join(value or "0" for value in client.mget(map(_name, regions)))


def invalidate(region: str) -> None:
    """Call this after the sales of a region changed."""
    client.incr(_name(region))
EOF

cat > /app/reports/sales.py <<'EOF'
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
    # Only now: a report computed before this moment may have the old sales.
    invalidate(region)
EOF
