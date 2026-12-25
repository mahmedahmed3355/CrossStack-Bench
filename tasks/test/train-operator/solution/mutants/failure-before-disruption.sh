#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail recovery
# forge-mutant: requirement a disruption explains the crashes of the other workers
# Looks for failed pods first.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/reconcile.py")
text = path.read_text()
edits = [
    ('    # When a machine goes away',
     '    if any(phase(pod) == "Failed" for pod in pods):\n        return "failed"\n    # When a machine goes away'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
