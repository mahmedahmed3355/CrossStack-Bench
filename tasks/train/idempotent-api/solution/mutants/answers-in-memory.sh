#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail idempotency
# forge-mutant: requirement all server processes know the answers, also after a restart
# Keeps the answers only in this process.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/idempotency.py")
text = path.read_text()
edits = [
    ('def claim(merchant',
     'MEMORY: dict = {}\n\n\ndef claim(merchant'),
    ('        if row["status"] is not None:\n            return row["status"], row["body"], json.loads(row["headers"])\n        if row["claimed_until"] > now:\n            return None',
     '        if row["status"] is not None:\n            return MEMORY.get((merchant, key), (409, b"{}", {}))\n        if row["claimed_until"] > now:\n            return None'),
    ('    return status, body, headers\n\n\ndef release',
     '    MEMORY[merchant, key] = (status, body, headers)\n    return status, body, headers\n\n\ndef release'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
