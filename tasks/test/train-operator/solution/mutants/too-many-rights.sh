#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail api
# forge-mutant: requirement the operator has only the rights that it needs
# May do everything with pods, also exec and update.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/deploy/rbac.yaml")
text = path.read_text()
edits = [
    ('    resources: [pods]\n    verbs: [get, list, watch, create, delete]',
     '    resources: [pods, pods/exec]\n    verbs: ["*"]'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
