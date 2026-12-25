#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail reduce
# forge-mutant: requirement metrics are computed over all records, not averaged over ranks
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/evalx/reduce.py')
text = path.read_text()
for old, new in [('    all_scores = [s for part, _ in everyone for s in part]\n    all_labels = [y for _, part in everyone for y in part]\n    return metrics(all_scores, all_labels)', '    parts = [metrics(s, y) for s, y in everyone]\n    result = metrics([s for part, _ in everyone for s in part], [y for _, part in everyone for y in part])\n    for key in ("log_loss", "accuracy"):\n        values = [p[key] for p in parts if p[key] is not None]\n        result[key] = sum(values) / len(values) if values else None\n    return result')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
