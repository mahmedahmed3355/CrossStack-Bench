#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail recovery
# forge-mutant: requirement a new round is in the status before a pod is deleted
# Deletes the old pods first.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/reconcile.py")
text = path.read_text()
edits = [
    ('    job = write_status(kube, job, state, current, now)\n',
     '    for pod in pods:\n        if round_of(pod) != state["round"]:\n            delete_pod(kube, pod)\n    job = write_status(kube, job, state, current, now)\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
