#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail supervision
# forge-mutant: requirement the supervisor gives up after MAX_FAILURES
# A service that cannot run is started again and again.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/deploy/supervise.sh")
text = path.read_text()
old, new = 'if [ "$count" -ge "$MAX_FAILURES" ]', 'if false'
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
