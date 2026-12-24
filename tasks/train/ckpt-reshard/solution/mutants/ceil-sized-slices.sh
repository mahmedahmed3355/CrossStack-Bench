#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail reshard
# forge-mutant: requirement slices follow the documented sizes
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/shardtrain/zero.py')
text = path.read_text()
for old, new in [('    size, extra = divmod(numel, world)\n    starts = [r * size + min(r, extra) for r in range(world + 1)]\n    return [(starts[r], starts[r + 1]) for r in range(world)]', '    size = (numel + world - 1) // world\n    return [(min(r * size, numel), min((r + 1) * size, numel)) for r in range(world)]')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
