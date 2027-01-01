#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail forward
# forge-mutant: requirement the block reduction merges every thread's partial result
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
p = Path('/app/fusedxent/csrc/forward.cu')
s = p.read_text()
old = 'for (unsigned stride = blockDim.x / 2; stride > 0; stride >>= 1)'
assert s.count(old) >= 1, 'pattern not found'
p.write_text(s.replace(old, 'for (unsigned stride = blockDim.x / 2; stride > 1; stride >>= 1)'))
PY
