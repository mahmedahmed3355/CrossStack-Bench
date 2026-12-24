#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail readiness
# forge-mutant: requirement several calls at the same moment start one service
# Right for one call after the other, but without a lock.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/deploy/start.sh")
text = path.read_text()
old, new = 'flock 9\n', ''
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
