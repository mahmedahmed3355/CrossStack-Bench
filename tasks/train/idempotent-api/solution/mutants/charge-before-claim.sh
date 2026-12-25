#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail idempotency
# forge-mutant: requirement the key is claimed before the bank is called
# Looks for the key, and only stores it when the payment is done.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/idempotency.py")
text = path.read_text()
edits = [
    ('            connection.execute(\n                "INSERT INTO requests (merchant, key, request, payment_id, claimed_until) VALUES (?, ?, ?, ?, ?)",\n                (merchant, key, request, payment_id, now + CLAIM_SECONDS))\n            return payment_id',
     '            return payment_id'),
    ('        if row["status"] is not None:   # this',
     '        if row is None:\n            connection.execute("INSERT INTO requests (merchant, key, request, payment_id, claimed_until) VALUES (?, ?, ?, ?, 0)",\n                               (merchant, key, json.dumps({k: payment[k] for k in ("amount", "currency", "description")}, sort_keys=True), payment["id"]))\n            row = {"status": None}\n        if row["status"] is not None:   # this'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
