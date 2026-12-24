#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail stampede
# Everybody computes a missing report.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/reports/cache.py")
text = path.read_text()
old, new = 'if not store.client.set(lock, token, nx=True, ex=LOCK_SECONDS):', 'if False:'
assert old in text
text = text.replace(old, new)
old, new = '            report = store.load(key)        # maybe it was finished just before we got the lock\n', ''
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
