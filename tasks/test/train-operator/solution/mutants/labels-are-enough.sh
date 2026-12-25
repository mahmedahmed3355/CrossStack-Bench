#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail recovery
# forge-mutant: requirement only pods that the job owns belong to it
# Finds pods by their labels.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/reconcile.py")
text = path.read_text()
edits = [
    ('        if any(owner["uid"] == meta["uid"] for owner in pod["metadata"].get("ownerReferences", []))\n',
     ''),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
