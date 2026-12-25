#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail reduce
# forge-mutant: requirement a score of exactly 0.5 predicts label 1
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/evalx/reduce.py')
text = path.read_text()
for old, new in [('if (s >= 0.5) == (y == 1)', 'if (s > 0.5) == (y == 1)')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
