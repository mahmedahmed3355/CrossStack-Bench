#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail conditional
# forge-mutant: requirement the check and the change are one step
# Somebody else can change the payment in between.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/conditional.py")
text = path.read_text()
edits = [
    ('    with db.transaction() as connection:        # nobody can change it between the check and the update\n        check(db.find_payment(connection, merchant, payment_id), if_match)\n',
     '    with db.reading() as connection:\n        check(db.find_payment(connection, merchant, payment_id), if_match)\n    with db.transaction() as connection:\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
