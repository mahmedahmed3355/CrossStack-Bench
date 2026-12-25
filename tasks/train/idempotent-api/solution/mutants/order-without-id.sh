#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail pagination
# forge-mutant: requirement equal times are ordered by id
# Leaves the order of payments of the same second to the database.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/listing.py")
text = path.read_text()
edits = [
    ('ORDER BY created_at DESC, id DESC',
     'ORDER BY created_at DESC, id ASC'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
