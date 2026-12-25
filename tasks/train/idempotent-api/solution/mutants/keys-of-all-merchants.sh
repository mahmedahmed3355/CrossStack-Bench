#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail idempotency
# forge-mutant: requirement keys of different merchants are independent
# Finds the key of any merchant.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/idempotency.py")
text = path.read_text()
edits = [
    ('"SELECT * FROM requests WHERE merchant = ? AND key = ?", (merchant, key)).fetchone()\n        if row is None:',
     '"SELECT * FROM requests WHERE key = ?", (key,)).fetchone()\n        if row is None:'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
