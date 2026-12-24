#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail shutdown
# forge-mutant: requirement the service gets a SIGTERM first
# SIGKILL at once: running requests are cut off.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/deploy/stop.sh")
text = path.read_text()
old, new = '        kill -TERM "$service" 2>/dev/null\n    fi', '        kill -KILL -- "-$service" 2>/dev/null\n    fi'
assert old in text
text = text.replace(old, new)
old, new = '[ -n "$supervisor" ] && kill -TERM "$supervisor" 2>/dev/null\n', ''
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
