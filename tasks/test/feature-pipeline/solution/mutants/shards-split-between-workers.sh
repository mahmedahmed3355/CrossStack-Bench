#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail loader
# forge-mutant: requirement the order does not depend on the number of workers
# Every worker has its own shards: each row comes once, but order and batch sizes change with num_workers.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/churn/loader.py")
text = path.read_text()
edits = [
    ('for position, rows in enumerate(self.epoch_rows()):',
     'for position, rows in enumerate(self.epoch_rows(number, count)):'),
    (' and (position - self.start_batch) % count == number:',
     ':'),
    ('def epoch_rows(self):',
     'def epoch_rows(self, worker, count):'),
    ('rng.permutation(len(self.files)):',
     'rng.permutation(len(self.files))[worker::count]:'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
