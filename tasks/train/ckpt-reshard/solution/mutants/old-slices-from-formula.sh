#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail reshard
# forge-mutant: requirement load() reads the saved slices from meta.json
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/shardtrain/checkpoint.py')
text = path.read_text()
for old, new in [('enumerate(meta["bounds"])', 'enumerate(shard_bounds(meta["numel"], meta["world_size"]))')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
