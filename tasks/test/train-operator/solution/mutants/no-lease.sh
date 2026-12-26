#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail watch
# forge-mutant: requirement only the holder of the lease works
# Starts to work before it has the lease.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/main.py")
text = path.read_text()
edits = [
    ('        lease.wait_for_it()\n',
     '        threading.Thread(target=lease.wait_for_it, daemon=True).start()\n        lease.renewed = time.monotonic() + 10**6\n        lease.keep = lambda: None\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
