#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail pagination
# forge-mutant: requirement made up cursors are refused
# Decodes whatever comes.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/listing.py")
text = path.read_text()
edits = [
    ('    if not hmac.compare_digest(sign(text).encode(), signature.encode()):\n        raise BadCursor\n    whose, which, created_at, payment_id = json.loads(base64.urlsafe_b64decode(text))',
     '    try:\n        whose, which, created_at, payment_id = json.loads(base64.urlsafe_b64decode(text))\n    except ValueError:\n        raise BadCursor from None'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
