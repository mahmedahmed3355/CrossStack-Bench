#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail ingest
# forge-mutant: requirement a version is an integer
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/evalx/ingest.py')
text = path.read_text()
for old, new in [('    if not (isinstance(version, int) and not isinstance(version, bool) and version >= 0):', '    if not (isinstance(version, (int, float)) and not isinstance(version, bool) and version >= 0):'), ('"version": version,', '"version": int(version),')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
