#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail reshard
# forge-mutant: requirement the first numel % world ranks get one element more
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/shardtrain/zero.py')
text = path.read_text()
for old, new in [('    starts = [r * size + min(r, extra) for r in range(world + 1)]', '    starts = [r * size for r in range(world)] + [numel]')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
