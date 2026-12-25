#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail recovery
# forge-mutant: requirement the processes that a worker started are stopped too
# Only stops the workers themselves.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/elastic/launch.py")
text = path.read_text()
edits = [
    ('def signal_groups(groups',
     'def signal_workers(groups'),
    ('            os.killpg(group, number)',
     '            os.kill(group, number)'),
    ('signal_groups(',
     'signal_workers('),
    ('left := groups & living_groups()',
     'left := {w.pid for w in workers if w.poll() is None}'),
    ('left = groups & living_groups()',
     'left = {w.pid for w in workers if w.poll() is None}'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
