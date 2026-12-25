#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail recovery
# forge-mutant: requirement a pod that is being deleted is not gone yet
# Only waits for old pods that it has not deleted yet.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/reconcile.py")
text = path.read_text()
edits = [
    ('    old = [pod for pod in pods if round_of(pod) != state["round"]]',
     '    old = [pod for pod in pods if round_of(pod) != state["round"] and "deletionTimestamp" not in pod["metadata"]]'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
