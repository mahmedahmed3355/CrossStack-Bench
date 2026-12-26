#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail worker
# forge-mutant: requirement last.pt is always complete
# Writes over the old checkpoint.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/trainer/worker.py")
text = path.read_text()
edits = [
    ('    unfinished = path.with_suffix(".tmp")\n',
     '    unfinished = path\n'),
    ('    os.replace(unfinished, path)\n',
     ''),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
