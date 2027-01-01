#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail build
# forge-mutant: requirement backward is launched with (rows, classes)
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
p = Path('/app/fusedxent/csrc/ops.cpp')
s = p.read_text()
old = 'grad.data_ptr(), logits.size(0), logits.size(1), ignore_index,'
assert s.count(old) >= 1, 'pattern not found'
p.write_text(s.replace(old, 'grad.data_ptr(), logits.size(1), logits.size(0), ignore_index,'))
PY
