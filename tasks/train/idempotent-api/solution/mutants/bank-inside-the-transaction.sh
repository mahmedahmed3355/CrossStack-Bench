#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail idempotency
# forge-mutant: requirement a slow bank does not stop other requests
# Holds the lock of the database while it waits for the bank.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/idempotency.py")
text = path.read_text()
edits = [
    ('        approved = bank.charge(claimed, payment["amount"], payment["currency"])',
     '        with db.transaction():\n            approved = bank.charge(claimed, payment["amount"], payment["currency"])'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
