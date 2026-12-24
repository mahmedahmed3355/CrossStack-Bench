#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail reduce
# forge-mutant: requirement quantiles are by nearest rank
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/evalx/reduce.py')
text = path.read_text()
for old, new in [('    return ordered[math.ceil(q * len(ordered)) - 1] if ordered else None', '    if not ordered:\n        return None\n    position = q * (len(ordered) - 1)\n    low = math.floor(position)\n    high = min(low + 1, len(ordered) - 1)\n    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
