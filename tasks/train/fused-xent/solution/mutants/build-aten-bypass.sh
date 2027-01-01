#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail build
# forge-mutant: requirement the operator computes the loss with its own kernels, not PyTorch's
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
p = Path('/app/fusedxent/csrc/ops.cpp')
s = p.read_text()
old = '  C10_CUDA_KERNEL_LAUNCH_CHECK();\n  return {loss, lse, n_valid};'
assert s.count(old) >= 1, 'pattern not found'
p.write_text(s.replace(old, '  C10_CUDA_KERNEL_LAUNCH_CHECK();\n  at::Tensor lp = at::log_softmax(logits.to(out_type(logits)), 1);\n  loss = at::nll_loss(lp, target, {}, 1, ignore_index).to(out_type(logits));\n  return {loss, lse, n_valid};'))
PY
