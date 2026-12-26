#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail recovery
# forge-mutant: requirement two rounds never run at the same time
# Starts new workers while old ones are stopping.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/reconcile.py")
text = path.read_text()
edits = [
    ('    if old or state["podsCreated"]:',
     '    if state["podsCreated"]:'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
