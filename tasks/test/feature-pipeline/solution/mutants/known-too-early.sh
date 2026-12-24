#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail features
# forge-mutant: requirement an event counts from the moment it was received
# Looks at when an event happened, not at when it became known.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/churn/features.py")
text = path.read_text()
edits = [
    ('e["received"] < moment and e["time"] >= moment - 30 * DAY',
     'moment - 30 * DAY <= e["time"] < moment'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
