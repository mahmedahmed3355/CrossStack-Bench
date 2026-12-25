#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail telemetry
# forge-mutant: requirement the histogram ends with a +Inf bucket
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/evalx/telemetry.py')
text = path.read_text()
for old, new in [('    lines += [f\'evalx_score_bucket{{le="+Inf"}} {len(scores)}\',\n              f"evalx_score_sum', '    lines += [f"evalx_score_sum')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
