#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail conditional
# forge-mutant: requirement a tag can contain commas
# Splits the list at every comma, and gives up when a part is no tag.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/payments/conditional.py")
text = path.read_text()
edits = [
    ('    return [(bool(weak), tag) for weak, tag in re.findall(r\'(W/)?("[^"]*")\', header)]',
     '    parts = [part.strip() for part in header.split(",")]\n    if not all(re.fullmatch(r\'(W/)?"[^"]*"\', part) for part in parts):\n        return []\n    return [(part.startswith("W/"), part.removeprefix("W/")) for part in parts]'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
