#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail shutdown
# forge-mutant: requirement stop.sh does not wait longer than needed
# stop.sh sleeps for the whole STOP_TIMEOUT.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/deploy/stop.sh")
text = path.read_text()
old, new = 'touch "$RUN/stop"\n', 'touch "$RUN/stop"\nsleep "$STOP_TIMEOUT" &\ntimer=$!\n'
assert old in text
text = text.replace(old, new)
old, new = 'rm -f "$RUN/service.pid"', 'wait "$timer"\nrm -f "$RUN/service.pid"'
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
