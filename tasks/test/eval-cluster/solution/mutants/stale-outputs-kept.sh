#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail job
# forge-mutant: requirement a run removes the outputs of an earlier run before it starts
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/evalx/__main__.py')
text = path.read_text()
for old, new in [('for stale in ("report.json", "metrics.prom"):\n    (out / stale).unlink(missing_ok=True)\n', '')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
