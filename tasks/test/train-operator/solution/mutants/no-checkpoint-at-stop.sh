#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail worker
# forge-mutant: requirement the step at which the workers stop is saved
# Loses the steps since the last checkpoint.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/trainer/worker.py")
text = path.read_text()
edits = [
    (' or done == total or stopping)',
     ' or done == total)'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
