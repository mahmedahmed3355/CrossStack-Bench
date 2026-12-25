#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail idempotency
# forge-mutant: requirement another payment is refused at once, also while the first one runs
# Only compares when the first request is done.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/idempotency.py")
text = path.read_text()
edits = [
    ('        if row["request"] != request:\n            raise HTTPException(422, "this Idempotency-Key was used for another request")\n        if row["status"] is not None:\n',
     '        if row["status"] is not None:\n            if row["request"] != request:\n                raise HTTPException(422, "this Idempotency-Key was used for another request")\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
