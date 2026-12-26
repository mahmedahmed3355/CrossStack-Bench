#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail api
# forge-mutant: requirement kubectl scale shows the workers of the current round
# The scale subresource reads the wrong field of the status.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/deploy/crd.yaml")
text = path.read_text()
edits = [
    ('statusReplicasPath: .status.workers',
     'statusReplicasPath: .status.targetWorkers'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
