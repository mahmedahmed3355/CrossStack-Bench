#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail idempotency
# forge-mutant: requirement another process takes over when a server has died
# A claim stays forever.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/idempotency.py")
text = path.read_text()
edits = [
    ('        if row["claimed_until"] > now:',
     '        if row["claimed_until"] > 0:'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
