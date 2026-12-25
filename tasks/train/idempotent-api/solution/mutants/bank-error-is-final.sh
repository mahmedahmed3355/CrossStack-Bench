#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail idempotency
# forge-mutant: requirement 502 is not a final answer
# Stores the 502 like any other answer.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/idempotency.py")
text = path.read_text()
edits = [
    ('        release(merchant, key)\n        raise',
     '        with db.transaction() as connection:\n            connection.execute("UPDATE requests SET status = 502, body = ?, headers = ? WHERE merchant = ? AND key = ?", (b"{}", "{}", merchant, key))\n        raise'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
