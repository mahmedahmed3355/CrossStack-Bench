#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail resume
# forge-mutant: requirement --batch-size is the batch of all workers together
# Every worker takes a batch of its own.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/elastic/train.py")
text = path.read_text()
edits = [
    ('    steps_per_epoch = math.ceil(len(x) / args.batch_size)',
     '    args.batch_size *= world\n    steps_per_epoch = math.ceil(len(x) / args.batch_size)'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
