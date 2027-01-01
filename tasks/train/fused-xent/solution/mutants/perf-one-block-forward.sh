#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail perf
# forge-mutant: requirement the forward pass runs one block per row
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
p = Path('/app/fusedxent/csrc/launch.h')
s = p.read_text()
old = '  return {static_cast<unsigned>(blocks > 0 ? blocks : 1), threads};\n}\n\ninline LaunchConfig backward_config'
assert s.count(old) >= 1, 'pattern not found'
p.write_text(s.replace(old, '  (void)blocks;\n  return {1, threads};\n}\n\ninline LaunchConfig backward_config'))
PY
