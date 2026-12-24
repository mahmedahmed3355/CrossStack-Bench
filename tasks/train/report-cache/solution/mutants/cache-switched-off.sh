#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail keys stampede invalidation
# No cache at all: always right, never fast.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/reports/cache.py")
text = path.read_text()
old, new = 'if not CACHE_ENABLED:', 'if True:'
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
