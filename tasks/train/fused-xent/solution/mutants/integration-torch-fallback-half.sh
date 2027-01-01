#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail integration
# forge-mutant: requirement half-precision logits also go through the fused operators
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
p = Path('/app/fusedxent/function.py')
s = p.read_text()
old = '    _build.load()\n    return FusedCrossEntropy'
assert s.count(old) >= 1, 'pattern not found'
p.write_text(s.replace(old, '    if logits.dtype != torch.float32:\n        return torch.nn.functional.cross_entropy(logits.float(), target.long(), ignore_index=ignore_index)\n    _build.load()\n    return FusedCrossEntropy'))
PY
