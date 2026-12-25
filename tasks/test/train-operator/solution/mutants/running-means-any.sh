#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail status
# forge-mutant: requirement Running means that all workers run
# One running worker is enough.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/status.py")
text = path.read_text()
edits = [
    ('"Running" if len(active) == state["workers"]',
     '"Running" if active'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
