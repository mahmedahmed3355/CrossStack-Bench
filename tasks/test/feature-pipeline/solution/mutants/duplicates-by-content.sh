#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail features
# forge-mutant: requirement events with different ids are different events
# Two events of the same user, time and type are taken for one.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/churn/features.py")
text = path.read_text()
edits = [
    ('                known = first.get(event["event_id"])\n',
     '                key = (event["user"], event["type"], event["time"], event["amount"])\n                known = first.get(key)\n'),
    ('first[event["event_id"]] = event',
     'first[key] = event'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
