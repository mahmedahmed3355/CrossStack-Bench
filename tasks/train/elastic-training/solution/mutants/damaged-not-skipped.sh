#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail checkpoint
# forge-mutant: requirement load_latest skips checkpoints that cannot be read
# A damaged newest checkpoint is taken for a fresh start.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/elastic/checkpoint.py")
text = path.read_text()
edits = [
    ('type(error).__name__}", file=sys.stderr)\n',
     'type(error).__name__}", file=sys.stderr)\n            return None\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
