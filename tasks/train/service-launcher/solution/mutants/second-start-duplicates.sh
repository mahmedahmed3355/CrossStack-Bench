#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail readiness
# forge-mutant: requirement there is never more than one supervisor and one service
# Every call starts another copy.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/deploy/start.sh")
text = path.read_text()
old, new = 'if supervisor_runs; then', 'if false; then'
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
