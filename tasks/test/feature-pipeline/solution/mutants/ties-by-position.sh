#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail training
# forge-mutant: requirement equal scores count half
# Equal scores are ranked by their position.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/churn/training.py")
text = path.read_text()
edits = [
    ('    _, group, counts = np.unique(scores, return_inverse=True, return_counts=True)\n    ranks = (np.cumsum(counts) - (counts - 1) / 2)[group]\n',
     '    ranks = np.empty(len(scores))\n    ranks[np.argsort(scores, kind="stable")] = np.arange(1, len(scores) + 1)\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
