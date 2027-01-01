#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail dtype
# forge-mutant: requirement bfloat16 results are rounded to nearest, not truncated
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
p = Path('/app/fusedxent/csrc/accum.cuh')
s = p.read_text()
old = '__float2bfloat16_rn(x)'
assert s.count(old) >= 1, 'pattern not found'
p.write_text(s.replace(old, '__float2bfloat16_rz(x)'))
PY
