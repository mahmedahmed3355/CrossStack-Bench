#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail pagination
# forge-mutant: requirement the cursor is a position in the list and not a number of payments
# Signs the cursor, but counts rows.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/listing.py")
text = path.read_text()
edits = [
    ('json.dumps([merchant, status, row["created_at"], row["id"]])',
     'json.dumps([merchant, status, *row])'),
    ('def write_cursor(merchant: str, status: str | None, row)',
     'def write_cursor(merchant: str, status: str | None, row: list)'),
    ('def read_cursor(cursor: str, merchant: str, status: str | None) -> tuple[int, str]:',
     'def read_cursor(cursor: str, merchant: str, status: str | None) -> tuple[int, int]:'),
    ('        query, values = f"{query} AND (created_at, id) < (?, ?)", [*values, *read_cursor(cursor, merchant, status)]\n',
     '        offset = read_cursor(cursor, merchant, status)[0]\n    else:\n        offset = 0\n'),
    ('LIMIT ?", [*values, limit + 1])',
     'LIMIT ? OFFSET ?", [*values, limit + 1, offset])'),
    ('write_cursor(merchant, status, rows[-1])',
     'write_cursor(merchant, status, [offset + limit, 0])'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
