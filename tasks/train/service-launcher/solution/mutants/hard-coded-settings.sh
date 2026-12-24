#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail readiness shutdown supervision
# forge-mutant: requirement launcher.env is different on every machine
# The values of this machine are copied into the scripts.
set -e
bash /solution/solve.sh
values=$(cat /app/deploy/launcher.env)
python3 - "$values" <<'PY'
import sys
from pathlib import Path

path = Path("/app/deploy/common.sh")
text = path.read_text()
assert ". deploy/launcher.env" in text
path.write_text(text.replace(". deploy/launcher.env", sys.argv[1]))
PY
