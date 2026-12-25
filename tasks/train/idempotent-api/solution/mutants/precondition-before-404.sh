#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail conditional
# forge-mutant: requirement a payment that does not exist is a 404
# Asks for If-Match first.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/conditional.py")
text = path.read_text()
edits = [
    ('    if db_row is None:\n        raise HTTPException(404, "no such payment")\n    if if_match is None:\n        raise HTTPException(428, "changes need If-Match with the ETag of the payment")\n',
     '    if if_match is None:\n        raise HTTPException(428, "changes need If-Match with the ETag of the payment")\n    if db_row is None:\n        raise HTTPException(404, "no such payment")\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
