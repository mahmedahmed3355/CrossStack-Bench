#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail elastic
# forge-mutant: requirement a smaller round that runs is left alone
# Compares the round with the wanted size and starts over again.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/sizing.py")
text = path.read_text()
edits = [
    ('if state["targetWorkers"] != spec["workers"]:',
     'if state["targetWorkers"] != spec["workers"] or (state["workers"] < spec["workers"] and not any(condition(p, "PodScheduled") for p in pods)):'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
