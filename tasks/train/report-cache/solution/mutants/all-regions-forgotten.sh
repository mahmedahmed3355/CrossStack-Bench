#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail invalidation
# The report for all regions keeps the old numbers.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/reports/invalidation.py")
text = path.read_text()
old, new = 'REGIONS if region == "all" else (region,)', '(region,)'
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
