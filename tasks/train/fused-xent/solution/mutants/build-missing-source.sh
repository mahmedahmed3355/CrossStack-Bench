#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail build
# forge-mutant: requirement every source file is compiled into the extension
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
p = Path('/app/fusedxent/_build.py')
s = p.read_text()
old = '"backward.cu", "reduce.cu"]'
assert s.count(old) >= 1, 'pattern not found'
p.write_text(s.replace(old, '"backward.cu"]'))
PY
