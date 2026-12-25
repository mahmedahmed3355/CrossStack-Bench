#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail ingest
# forge-mutant: requirement true and false are not labels
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/evalx/ingest.py')
text = path.read_text()
for old, new in [('    if type(label) is not int or label not in (0, 1):', '    if not isinstance(label, int) or label not in (0, 1):')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
