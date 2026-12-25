#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail ingest
# forge-mutant: requirement pos counts every line of the file, also ignored ones
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/evalx/ingest.py')
text = path.read_text()
for old, new in [('for number, line in enumerate(text.split("\\n")):\n        if not line.strip():\n            continue\n', 'for number, line in enumerate(l for l in text.split("\\n") if l.strip()):\n')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
