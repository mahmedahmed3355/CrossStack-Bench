#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail checkpoint
# forge-mutant: requirement old checkpoints stay until the new one is complete
# Makes room before it writes.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/elastic/checkpoint.py")
text = path.read_text()
edits = [
    ('    unfinished = folder / "unfinished.tmp"\n',
     '    unfinished = folder / "unfinished.tmp"\n    for path in list(checkpoints(folder).values())[max(keep - 1, 0):]:\n        path.unlink()\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
