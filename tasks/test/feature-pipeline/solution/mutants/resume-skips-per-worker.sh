#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail loader
# forge-mutant: requirement start_batch counts the batches of all workers together
# Every worker skips start_batch of its own batches.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/churn/loader.py")
text = path.read_text()
edits = [
    ('if position >= self.start_batch and (position - self.start_batch) % count == number:',
     'if position % count == number and position // count >= self.start_batch:'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
