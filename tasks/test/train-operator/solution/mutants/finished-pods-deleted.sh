#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail recovery
# forge-mutant: requirement pods that have ended stay when the job is over
# Removes all pods of a job that failed.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/reconcile.py")
text = path.read_text()
edits = [
    ('            if phase(pod) not in FINAL:\n                delete_pod(kube, pod)\n        return\n\n    old',
     '            delete_pod(kube, pod)\n        return\n\n    old'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
