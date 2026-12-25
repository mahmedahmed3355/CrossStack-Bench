#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail gang
# forge-mutant: requirement the kubelet does not restart workers in place
# Uses OnFailure.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/resources.py")
text = path.read_text()
edits = [
    ('"restartPolicy": "Never"',
     '"restartPolicy": "OnFailure"'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
