#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail integration
# forge-mutant: requirement the gradient is scaled by the gradient of the loss
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
p = Path('/app/fusedxent/function.py')
s = p.read_text()
old = 'torch.ops.fusedxent.backward(grad_loss.contiguous(),'
assert s.count(old) >= 1, 'pattern not found'
p.write_text(s.replace(old, 'torch.ops.fusedxent.backward(torch.ones_like(grad_loss),'))
PY
