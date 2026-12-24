"""Print a report: python -m reports north --currency EUR --group-by month --filter channel=web"""

import argparse
import json
import time

from reports.cache import get_report

parser = argparse.ArgumentParser(prog="reports")
parser.add_argument("region")
parser.add_argument("--currency", default="USD")
parser.add_argument("--group-by", default="product")
parser.add_argument("--filter", action="append", default=[], metavar="FIELD=VALUE")
args = parser.parse_args()

filters = {}
for item in args.filter:
    field, _, value = item.partition("=")
    filters.setdefault(field, []).append(value)
started = time.perf_counter()
report = get_report(args.region, args.currency, args.group_by, filters)
print(json.dumps(report, indent=2))
print(f"{time.perf_counter() - started:.3f} seconds")
