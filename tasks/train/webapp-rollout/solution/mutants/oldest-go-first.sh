#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail replicas
# forge-mutant: requirement among equals the newest pods go first
# Deletes the pods that run longest.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/scaling.py")
text = path.read_text()
edits = [
    ('key=lambda pod: pod["metadata"]["creationTimestamp"], reverse=True',
     'key=lambda pod: pod["metadata"]["creationTimestamp"]'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
