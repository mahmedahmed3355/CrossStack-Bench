#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail threads
# forge-mutant: requirement concurrent labels() calls with the same values share one child
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/metrics/core.py')
text = path.read_text()
for old, new in [('        with self._lock:\n            child = self._children.get(key)\n            if child is None:\n                child = self._children[key] = self._new_child()\n        return child', '        if key not in self._children:\n            self._children[key] = self._new_child()\n        return self._children[key]')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
