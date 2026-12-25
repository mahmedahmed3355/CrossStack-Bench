#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail pagination
# forge-mutant: requirement all server processes accept the cursors of the others
# Every process has a secret of its own.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/listing.py")
text = path.read_text()
edits = [
    ('def sign(text',
     'SECRET = os.urandom(16).hex()\n\n\ndef sign(text'),
    ('os.environ.get("CURSOR_SECRET", "for development only")',
     'SECRET'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
