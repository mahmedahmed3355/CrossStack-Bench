#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail save
# forge-mutant: requirement a shard is never visible under its final name before it is complete
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/shardtrain/checkpoint.py')
text = path.read_text()
for old, new in [('_write_atomically(path / f"shard-{rank}-of-{world}.pt", lambda p: torch.save(shard, p))', 'torch.save(shard, path / f"shard-{rank}-of-{world}.pt")')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
