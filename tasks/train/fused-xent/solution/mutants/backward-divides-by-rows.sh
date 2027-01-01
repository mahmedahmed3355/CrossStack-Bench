#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail backward
# forge-mutant: requirement the gradient is divided by the number of rows that are not ignored
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
p = Path('/app/fusedxent/csrc/backward.cu')
s = p.read_text()
old = 'static_cast<A>(*grad_loss) / static_cast<A>(n)'
assert s.count(old) >= 1, 'pattern not found'
p.write_text(s.replace(old, 'static_cast<A>(*grad_loss) / static_cast<A>(rows)'))
PY
