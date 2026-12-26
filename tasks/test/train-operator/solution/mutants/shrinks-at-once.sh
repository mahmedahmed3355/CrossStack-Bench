#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail elastic
# forge-mutant: requirement waits scheduleTimeoutSeconds before a job gets smaller
# Shrinks as soon as a pod finds no room.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/sizing.py")
text = path.read_text()
edits = [
    ('if not waits or max(waits) < spec["scheduleTimeoutSeconds"]:',
     'if not waits:'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
