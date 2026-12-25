#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail ingest
# forge-mutant: requirement rank r reads the shards whose index is r modulo the world size
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/evalx/ingest.py')
text = path.read_text()
for old, new in [('    return [shard for index, shard in enumerate(shards) if index % world == rank]', '    size = -(-len(shards) // world)\n    return shards[rank * size:(rank + 1) * size]')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
