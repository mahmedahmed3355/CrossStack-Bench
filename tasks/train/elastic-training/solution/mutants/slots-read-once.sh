#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail recovery
# forge-mutant: requirement the slots are read before every round
# Reads the number of slots only at the start.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/elastic/launch.py")
text = path.read_text()
edits = [
    ('def run(args) -> int:\n    signal.signal(signal.SIGTERM, on_sigterm)\n    try:\n',
     'def run(args) -> int:\n    signal.signal(signal.SIGTERM, on_sigterm)\n    try:\n        args.workers = world_size(args)\n        args.slots_file = None\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
