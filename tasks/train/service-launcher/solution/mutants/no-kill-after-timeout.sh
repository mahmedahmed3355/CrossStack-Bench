#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail shutdown
# forge-mutant: requirement what is still there after STOP_TIMEOUT gets a SIGKILL
# stop.sh gives up when the service does not react.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/deploy/stop.sh")
text = path.read_text()
old, new = '            kill -KILL -- "-$group" 2>/dev/null\n        done\n        [ -z "$left" ] && kill -KILL "$supervisor" 2>/dev/null\n', '            echo "$group does not stop"\n        done\n        exit 1\n'
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
