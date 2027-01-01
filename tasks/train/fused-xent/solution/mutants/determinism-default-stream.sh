#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail determinism
# forge-mutant: requirement the reduction runs on the caller's stream
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
p = Path('/app/fusedxent/csrc/reduce.cu')
s = p.read_text()
old = '<<<1, kReduceThreads, 0, stream>>>'
assert s.count(old) >= 2, 'pattern not found'
p.write_text(s.replace(old, '<<<1, kReduceThreads>>>'))
PY
