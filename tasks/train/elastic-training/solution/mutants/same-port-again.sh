#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail recovery
# forge-mutant: requirement MASTER_PORT is free when a round starts
# Uses the port of the first round forever.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/elastic/launch.py")
text = path.read_text()
edits = [
    ('    world, port = world_size(args), free_port()',
     '    world, port = world_size(args), args.port'),
    ('    signal.signal(signal.SIGTERM, on_sigterm)\n',
     '    signal.signal(signal.SIGTERM, on_sigterm)\n    args.port = free_port()\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
