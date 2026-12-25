#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail idempotency
# forge-mutant: requirement the stored answer is repeated byte for byte
# Reads the payment again for every repeated request.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/idempotency.py")
text = path.read_text()
edits = [
    ('            return row["status"], row["body"], json.loads(row["headers"])\n        if row["claimed_until"]',
     '            stored = db.find_payment(connection, merchant, row["payment_id"])\n            body = json.dumps(db.public(stored)).encode() if stored else row["body"]\n            return row["status"], body, json.loads(row["headers"])\n        if row["claimed_until"]'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
