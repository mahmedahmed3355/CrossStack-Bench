#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail stampede
# A failed computation blocks the report until the lock ends.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/reports/cache.py")
text = path.read_text()
old, new = '        finally:\n            _release(keys=[lock], args=[token])\n', '        finally:\n            if report is not None:\n                _release(keys=[lock], args=[token])\n'
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
