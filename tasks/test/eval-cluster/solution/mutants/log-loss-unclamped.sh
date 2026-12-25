#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail reduce
# forge-mutant: requirement scores are clamped before the logarithm
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/evalx/reduce.py')
text = path.read_text()
for old, new in [('        p = min(max(s, 1e-12), 1 - 1e-12)\n        losses.append(-math.log(p) if y == 1 else -math.log(1 - p))', '        losses.append(-math.log(max(s, 1e-300)) if y == 1 else -math.log(max(1 - s, 1e-300)))')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
