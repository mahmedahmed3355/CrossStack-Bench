#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail job
# forge-mutant: requirement a shard that cannot be read fails the job
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/evalx/run.py')
text = path.read_text()
for old, new in [('        found, bad = ingest.read_shard(path, shards.index(path))', '        try:\n            found, bad = ingest.read_shard(path, shards.index(path))\n        except OSError:\n            continue')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
