#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail stampede
# The lock only works between the threads of one process.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/reports/cache.py")
text = path.read_text()
old, new = 'import time\n', 'import threading\nimport time\n'
assert old in text
text = text.replace(old, new)
old, new = 'POLL_SECONDS = 0.05\n', 'POLL_SECONDS = 0.05\nLOCK = threading.Lock()\n'
assert old in text
text = text.replace(old, new)
old, new = 'store.client.set(lock, token, nx=True, ex=LOCK_SECONDS)', 'LOCK.acquire(blocking=False)'
assert old in text
text = text.replace(old, new)
old, new = '_release(keys=[lock], args=[token])', 'LOCK.release()'
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
