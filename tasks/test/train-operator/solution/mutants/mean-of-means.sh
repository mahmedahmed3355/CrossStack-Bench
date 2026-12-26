#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail worker
# forge-mutant: requirement the gradient is that of the mean over the whole batch
# Averages the means of parts that have different sizes.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/trainer/worker.py")
text = path.read_text()
edits = [
    ('.sum() * world / len(batch)',
     '.sum() / max(1, len(mine))'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
