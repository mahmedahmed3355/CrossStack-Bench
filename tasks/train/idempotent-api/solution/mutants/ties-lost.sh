#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail pagination
# forge-mutant: requirement payments of the same second are all listed
# The position is only the time.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/listing.py")
text = path.read_text()
edits = [
    ('AND (created_at, id) < (?, ?)", [*values, *read_cursor(cursor, merchant, status)]',
     'AND created_at < ?", [*values, read_cursor(cursor, merchant, status)[0]]'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
