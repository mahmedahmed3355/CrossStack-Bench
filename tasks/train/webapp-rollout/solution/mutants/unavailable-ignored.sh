#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail rollout
# forge-mutant: requirement old pods are deleted as fast as maxUnavailable allows
# Never lets a pod go before a new one is ready.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/rollout.py")
text = path.read_text()
edits = [
    ('spec["replicas"] - spec["maxUnavailable"]',
     'spec["replicas"]'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
