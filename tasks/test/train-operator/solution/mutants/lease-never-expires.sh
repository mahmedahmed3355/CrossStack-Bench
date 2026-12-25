#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail watch
# forge-mutant: requirement takes over when the holder is gone
# Waits for a release that a dead operator cannot give.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/main.py")
text = path.read_text()
edits = [
    ('            if started - self.seen_at < spec.get("leaseDurationSeconds", self.seconds):\n                return False',
     '            return False'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
