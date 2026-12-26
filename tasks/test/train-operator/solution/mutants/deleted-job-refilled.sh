#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail recovery
# forge-mutant: requirement a job that is being deleted is left alone
# Goes on creating pods for it.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/reconcile.py")
text = path.read_text()
edits = [
    ('    if "deletionTimestamp" in job["metadata"]:\n        return                                      # the garbage collector removes what belongs to it\n',
     ''),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
