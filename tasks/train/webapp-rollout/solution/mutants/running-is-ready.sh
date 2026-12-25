#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail rollout
# forge-mutant: requirement only ready pods serve
# Takes running pods for ready ones.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/rollout.py")
text = path.read_text()
edits = [
    ('    conditions = pod.get("status", {}).get("conditions", [])\n    return any(c["type"] == "Ready" and c["status"] == "True" for c in conditions)',
     '    return pod.get("status", {}).get("phase") == "Running"'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
