#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail keys
# The key has no region, so north and south share a report.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/reports/keys.py")
text = path.read_text()
old, new = 'json.dumps([region, currency', 'json.dumps([currency'
assert old in text
text = text.replace(old, new)
old, new = 'f"report:{region}:{', 'f"report:{'
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
