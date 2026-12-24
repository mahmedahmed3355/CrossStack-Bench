#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail training
# forge-mutant: requirement normalization uses the training rows only
# Mean and standard deviation include the validation rows.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/churn/training.py")
text = path.read_text()
edits = [
    ('table["x"][train_rows].mean(axis=0), table["x"][train_rows].std(axis=0)',
     'table["x"].mean(axis=0), table["x"].std(axis=0)'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
