#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail rollout
# forge-mutant: requirement back to an earlier version is back to its revision
# Every change of the app has a revision of its own.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/rollout.py")
text = path.read_text()
edits = [
    ('    return hashlib.sha256(json.dumps(template, sort_keys=True).encode()).hexdigest()[:10]',
     '    template["generation"] = app["metadata"]["generation"]\n    return hashlib.sha256(json.dumps(template, sort_keys=True).encode()).hexdigest()[:10]'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
