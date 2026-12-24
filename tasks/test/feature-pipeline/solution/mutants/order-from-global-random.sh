#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail loader
# forge-mutant: requirement the order comes from the seed and not from global random state
# Seeds the shuffle with the global generator of torch.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/churn/loader.py")
text = path.read_text()
edits = [
    ('rng = np.random.default_rng([self.seed, self.epoch])',
     'rng = np.random.default_rng(int(torch.randint(2**31, (1,))))'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
