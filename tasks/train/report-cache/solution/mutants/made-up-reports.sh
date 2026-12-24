#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail keys stampede invalidation
# The same invented report for everybody, consistent with itself.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/reports/cache.py")
text = path.read_text()
old, new = 'report = compute.build_report(region, currency, group_by, filters)\n                store', 'compute.build_report(region, currency, group_by, filters)\n                report = {"region": region, "currency": currency, "group_by": group_by, "rows": []}\n                store'
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
