#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail training
# forge-mutant: requirement rows with the time of the cut are all for validation
# Splits at a position, so rows of the same moment end up on both sides.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/churn/training.py")
text = path.read_text()
edits = [
    ('    cut = np.sort(times)[len(times) - int(len(times) * VAL_FRACTION)]\n    return np.flatnonzero(times < cut), np.flatnonzero(times >= cut)',
     '    order = np.argsort(times, kind="stable")\n    cut = len(times) - int(len(times) * VAL_FRACTION)\n    return order[:cut], order[cut:]'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
