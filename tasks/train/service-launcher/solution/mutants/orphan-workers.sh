#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail shutdown
# forge-mutant: requirement all workers are gone when stop.sh exits
# Only the main process is stopped and waited for.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/deploy/stop.sh")
text = path.read_text()
old, new = '        group_alive "$group" && left="$left $group"', '        alive "$group" && left="$left $group"'
assert old in text
text = text.replace(old, new)
old, new = 'kill -KILL -- "-$group"', 'kill -KILL "$group"'
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
