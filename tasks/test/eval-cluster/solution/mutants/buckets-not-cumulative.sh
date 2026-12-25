#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail telemetry
# forge-mutant: requirement histogram buckets are cumulative
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/evalx/telemetry.py')
text = path.read_text()
for old, new in [('    for bound in BOUNDS:\n        lines.append(f\'evalx_score_bucket{{le="{bound}"}} {sum(1 for s in scores if s <= float(bound))}\')', '    previous = float("-inf")\n    for bound in BOUNDS:\n        lines.append(f\'evalx_score_bucket{{le="{bound}"}} {sum(1 for s in scores if previous < s <= float(bound))}\')\n        previous = float(bound)')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
