#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail status
# forge-mutant: requirement Restarting is shown until the new pods are created
# Calls it Pending.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/status.py")
text = path.read_text()
edits = [
    ('"Restarting" if state["round"] > 0 else "Pending"',
     '"Pending"'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
