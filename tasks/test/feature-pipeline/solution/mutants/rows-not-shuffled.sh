#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail loader
# forge-mutant: requirement the rows inside a shard are shuffled
# Only the order of the shards is random.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/churn/loader.py")
text = path.read_text()
edits = [
    ('rng.permutation(len(shard["id"]))',
     'range(len(shard["id"]))'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
