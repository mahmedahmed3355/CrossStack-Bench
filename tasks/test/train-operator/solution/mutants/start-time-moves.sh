#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail status
# forge-mutant: requirement startTime never changes
# Every later round sets it again.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/status.py")
text = path.read_text()
edits = [
    ('    if "startTime" in old:',
     '    if "startTime" in old and old["phase"] == phase:'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
