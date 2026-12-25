#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail checkpoint
# forge-mutant: requirement files left over from a killed save are removed
# Uses a new temporary name every time and never cleans up.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/elastic/checkpoint.py")
text = path.read_text()
edits = [
    ('"unfinished.tmp"',
     'f"unfinished-{step}.tmp"'),
    ('for path in folder.iterdir()',
     'for path in checkpoints(folder).values()'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
