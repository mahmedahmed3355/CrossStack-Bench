#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail backward
# forge-mutant: requirement every element gets its gradient, whatever rows * classes is
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
p = Path('/app/fusedxent/csrc/backward.cu')
s = p.read_text()
old = 'threadIdx.x; i < numel; i += stride)'
assert s.count(old) >= 1, 'pattern not found'
p.write_text(s.replace(old, 'threadIdx.x; i < numel / 4 * 4; i += stride)'))
PY
