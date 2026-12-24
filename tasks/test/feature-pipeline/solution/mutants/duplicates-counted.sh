#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail features
# forge-mutant: requirement an event that is delivered twice is one event
# Every delivery is counted.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/churn/features.py")
text = path.read_text()
edits = [
    ('first[event["event_id"]] = event',
     'first[len(first)] = event'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
