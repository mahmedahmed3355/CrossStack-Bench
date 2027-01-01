#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail perf
# forge-mutant: requirement the backward pass uses enough blocks to fill the GPU
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
p = Path('/app/fusedxent/csrc/launch.h')
s = p.read_text()
old = '  if (blocks > (int64_t(1) << 20)) blocks = int64_t(1) << 20;'
assert s.count(old) >= 1, 'pattern not found'
p.write_text(s.replace(old, '  blocks = 1;'))
PY
