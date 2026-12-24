#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail supervision
# forge-mutant: requirement only failures in the last FAILURE_WINDOW seconds count
# A few failures in a long time end the supervisor.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/deploy/supervise.sh")
text = path.read_text()
old, new = '[ $((now - time)) -lt "$FAILURE_WINDOW" ] && ', ''
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
