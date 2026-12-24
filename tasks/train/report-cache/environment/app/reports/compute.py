"""The slow part: a report from the raw sales."""

import csv
import json

from reports.config import DATA_DIR, GROUPS, REGIONS


def build_report(region: str, currency: str, group_by: str, filters: dict[str, list[str]]) -> dict:
    """Read all sales of the region ("all" for every region) and add them up."""
    rates = json.loads((DATA_DIR / "rates.json").read_text())
    if region not in (*REGIONS, "all") or currency not in rates or group_by not in GROUPS:
        raise ValueError(f"no such report: {region!r}, {currency!r}, {group_by!r}")
    if not set(filters) <= set(GROUPS):
        raise ValueError(f"unknown filters: {sorted(set(filters) - set(GROUPS))}")

    groups = {}
    for name in REGIONS if region == "all" else (region,):
        with open(DATA_DIR / f"{name}.csv", newline="") as f:
            for sale in csv.DictReader(f):
                if all(sale[field] in allowed for field, allowed in filters.items()):
                    group = groups.setdefault(sale[group_by], {"units": 0, "cents": 0})
                    group["units"] += int(sale["units"])
                    group["cents"] += int(sale["cents"])
    return {
        "region": region,
        "currency": currency,
        "group_by": group_by,
        "rows": [
            {"name": name, "units": g["units"], "cents": g["cents"] * rates[currency] // 1_000_000}
            for name, g in sorted(groups.items())
        ],
    }
