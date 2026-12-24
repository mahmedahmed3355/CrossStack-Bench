#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail save
# forge-mutant: requirement meta.json is written only after every rank wrote its files
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/shardtrain/checkpoint.py')
text = path.read_text()
for old, new in [('    path.mkdir(parents=True, exist_ok=True)\n    shard = ', '    path.mkdir(parents=True, exist_ok=True)\n    bounds = [None] * world\n    dist.all_gather_object(bounds, [state["start"], state["end"]])\n    shard = '), ('    bounds = [None] * world\n    dist.all_gather_object(bounds, [state["start"], state["end"]])\n    if rank == 0:', '    if rank == 0:')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
