#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail threads
# forge-mutant: requirement collect() works while other threads make children
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/metrics/core.py')
text = path.read_text()
for old, new in [('        with self._lock:\n            children = list(self._children.items())\n        for key, child in children:', '        for key, child in self._children.items():')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
