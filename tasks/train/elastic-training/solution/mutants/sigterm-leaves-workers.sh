#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail recovery
# forge-mutant: requirement SIGTERM to the launcher stops the workers
# The launcher ends and the workers go on.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/elastic/launch.py")
text = path.read_text()
edits = [
    ('    global stopped\n    stopped = True',
     '    os._exit(143)'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
