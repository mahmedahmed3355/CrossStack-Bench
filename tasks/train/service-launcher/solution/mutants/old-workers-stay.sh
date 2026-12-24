#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail supervision
# forge-mutant: requirement what is left of the old process group is removed before a restart
# Every crash leaves another set of workers.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/deploy/supervise.sh")
text = path.read_text()
old, new = '    kill -KILL -- "-$service" 2>/dev/null\n    service=""', '    service=""'
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
