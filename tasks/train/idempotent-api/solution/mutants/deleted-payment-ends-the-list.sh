#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail pagination
# forge-mutant: requirement the payment at the end of the last page can be deleted
# Looks up the payment of the cursor.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/listing.py")
text = path.read_text()
edits = [
    ('    return created_at, payment_id\n',
     '    with db.reading() as connection:\n        if db.find_payment(connection, merchant, payment_id) is None:\n            raise BadCursor\n    return created_at, payment_id\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
