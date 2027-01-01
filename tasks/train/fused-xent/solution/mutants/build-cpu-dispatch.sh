#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail build
# forge-mutant: requirement the operators are registered for CUDA tensors
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
p = Path('/app/fusedxent/csrc/ops.cpp')
s = p.read_text()
old = 'TORCH_LIBRARY_IMPL(fusedxent, CUDA, m)'
assert s.count(old) >= 1, 'pattern not found'
p.write_text(s.replace(old, 'TORCH_LIBRARY_IMPL(fusedxent, CPU, m)'))
PY
