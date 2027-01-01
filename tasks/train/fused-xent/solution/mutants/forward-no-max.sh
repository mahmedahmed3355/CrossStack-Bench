#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail forward
# forge-mutant: requirement logsumexp subtracts the running maximum (no overflow for large logits)
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
p = Path('/app/fusedxent/csrc/forward.cu')
s = p.read_text()
old = 'A l = total.m + acc_log(total.s);'
assert s.count(old) >= 1, 'pattern not found'
p.write_text(s.replace(old, 'A l = acc_log(total.s * acc_exp(total.m));'))
PY
