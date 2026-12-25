#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail dedup
# forge-mutant: requirement on equal versions the latest copy wins
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/evalx/dedup.py')
text = path.read_text()
for old, new in [('return (record["version"], tuple(record["pos"]))', 'return (record["version"], tuple(-p for p in record["pos"]))')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
