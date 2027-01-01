#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail backward
# forge-mutant: requirement the gradient is softmax minus one-hot, not the reverse
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
p = Path('/app/fusedxent/csrc/backward.cu')
s = p.read_text()
old = 'g = (p - (col == t ? A(1) : A(0))) * scale;'
assert s.count(old) >= 1, 'pattern not found'
p.write_text(s.replace(old, 'g = ((col == t ? A(1) : A(0)) - p) * scale;'))
PY
