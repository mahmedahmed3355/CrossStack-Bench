#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail keys
# Reports never expire.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/reports/store.py")
text = path.read_text()
old, new = ', ex=TTL_SECONDS', ''
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
