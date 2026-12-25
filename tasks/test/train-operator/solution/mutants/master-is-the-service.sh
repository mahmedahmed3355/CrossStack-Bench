#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail gang
# forge-mutant: requirement MASTER_ADDR is the pod with rank 0
# The name of the Service leads to any of the pods.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/resources.py")
text = path.read_text()
edits = [
    ('f"{pod_name(job, round_, 0)}.{meta[\'name\']}.{meta[\'namespace\']}.svc"',
     'f"{meta[\'name\']}.{meta[\'namespace\']}.svc"'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
