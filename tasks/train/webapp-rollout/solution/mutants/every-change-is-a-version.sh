#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail rollout
# forge-mutant: requirement replicas are not part of the version
# The revision is made from the whole spec.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/rollout.py")
text = path.read_text()
edits = [
    ('{"image": app["spec"]["image"], "env": app["spec"]["env"]}',
     'app["spec"]'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
