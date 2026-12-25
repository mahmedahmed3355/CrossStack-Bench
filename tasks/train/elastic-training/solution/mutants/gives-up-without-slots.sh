#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail recovery
# forge-mutant: requirement the launcher waits until there are enough slots
# Ends when there are not enough slots.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/elastic/launch.py")
text = path.read_text()
edits = [
    ('            return min(args.workers, slots)\n        pause()',
     '            return min(args.workers, slots)\n        sys.exit(1)'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
