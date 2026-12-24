#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail keys
# The same filters in another order miss the cache.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/reports/keys.py")
text = path.read_text()
old, new = 'sorted(set(values))', 'list(values)'
assert old in text
text = text.replace(old, new)
old, new = ', sort_keys=True', ''
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
