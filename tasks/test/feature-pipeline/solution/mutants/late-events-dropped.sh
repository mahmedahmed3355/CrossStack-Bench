#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail features
# forge-mutant: requirement late events are not lost
# Events that took more than a day to arrive are thrown away.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/churn/features.py")
text = path.read_text()
edits = [
    ('                known = first.get',
     '                if event["received"] - event["time"] > DAY:\n                    continue\n                known = first.get'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
