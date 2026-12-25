#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail ingest
# forge-mutant: requirement every shard is read, also when they do not divide evenly
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/evalx/ingest.py')
text = path.read_text()
for old, new in [('    return [shard for index, shard in enumerate(shards) if index % world == rank]', '    per_rank = len(shards) // world\n    return shards[rank * per_rank:(rank + 1) * per_rank]')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
