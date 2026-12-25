#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail recovery
# forge-mutant: requirement a worker that ended with 0 needs no heartbeat
# Also expects heartbeats of workers that are done.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/elastic/launch.py")
text = path.read_text()
edits = [
    ('        if code == 0:\n            continue\n        if code is not None:',
     '        if code:'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
