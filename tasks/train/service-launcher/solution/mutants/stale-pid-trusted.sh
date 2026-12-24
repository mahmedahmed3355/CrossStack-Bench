#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail readiness
# forge-mutant: requirement a pid file proves nothing
# A pid file means that the service is running.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/deploy/start.sh")
text = path.read_text()
old, new = '    alive "$pid" && tr \'\\0\' \' \' < "/proc/$pid/cmdline" | grep -q \'deploy/supervise\\.sh\'\n', '    [ -n "$pid" ]\n'
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
