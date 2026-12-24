#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail training
# forge-mutant: requirement validation rows are later than all training rows
# A random split, with a fixed seed.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/churn/training.py")
text = path.read_text()
edits = [
    ('    cut = np.sort(times)[len(times) - int(len(times) * VAL_FRACTION)]\n    return np.flatnonzero(times < cut), np.flatnonzero(times >= cut)',
     '    order = np.random.default_rng(0).permutation(len(times))\n    cut = len(times) - int(len(times) * VAL_FRACTION)\n    return np.sort(order[:cut]), np.sort(order[cut:])'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
