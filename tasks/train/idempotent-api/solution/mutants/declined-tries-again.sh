#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail idempotency
# forge-mutant: requirement a declined payment is a final answer
# Asks the bank again after a 402.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/idempotency.py")
text = path.read_text()
edits = [
    ('        body = json.dumps(content).encode()\n',
     '        body = json.dumps(content).encode()\n        if not approved:\n            connection.execute("UPDATE requests SET claimed_until = 0 WHERE merchant = ? AND key = ?", (merchant, key))\n            return status, body, headers\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
