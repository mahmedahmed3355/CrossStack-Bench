#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail worker
# forge-mutant: requirement val_loss is the mean over all rows
# Averages the means of the workers.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/trainer/worker.py")
text = path.read_text()
edits = [
    ('sums = torch.stack([errors.sum(), torch.tensor(float(len(errors)), dtype=torch.float64)])',
     'sums = torch.stack([errors.mean(), torch.tensor(1.0, dtype=torch.float64)])'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
