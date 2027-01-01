#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail forward
# forge-mutant: requirement ignore_index may be any integer, also a valid class
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
p = Path('/app/fusedxent/csrc/forward.cu')
s = p.read_text()
old = 'row_loss[row] = t == ignore_index ?'
assert s.count(old) >= 1, 'pattern not found'
p.write_text(s.replace(old, 'row_loss[row] = t < 0 ?'))
PY
