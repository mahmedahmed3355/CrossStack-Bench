#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail watch
# forge-mutant: requirement the operator survives a broken connection
# An error of a watch ends the process.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/main.py")
text = path.read_text()
edits = [
    ('            log.warning("watch of %s: %s", list_path, error)\n',
     '            log.warning("watch of %s: %s", list_path, error)\n            os._exit(1)\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
