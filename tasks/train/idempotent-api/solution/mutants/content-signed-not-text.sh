#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail pagination
# forge-mutant: requirement a cursor with one other character is refused
# Signs the decoded content, and base64 has several texts for one content.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/listing.py")
text = path.read_text()
edits = [
    ('    if not hmac.compare_digest(sign(text).encode(), signature.encode()):\n        raise BadCursor\n',
     '    try:\n        content = base64.urlsafe_b64decode(text).decode()\n    except ValueError:\n        raise BadCursor from None\n    if not hmac.compare_digest(sign(content).encode(), signature.encode()):\n        raise BadCursor\n'),
    ('{sign(text)}"',
     '{sign(content)}"'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
