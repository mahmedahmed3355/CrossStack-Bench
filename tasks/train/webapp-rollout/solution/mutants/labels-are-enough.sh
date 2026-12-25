#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail replicas
# forge-mutant: requirement pods of other owners are not counted
# Believes the labels.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/scaling.py")
text = path.read_text()
edits = [
    ('        if any(owner["uid"] == uid for owner in pod["metadata"].get("ownerReferences", []))\n        and "deletion',
     '        if "deletion'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
