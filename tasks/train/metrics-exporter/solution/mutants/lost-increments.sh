#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail threads
# forge-mutant: requirement concurrent increments are never lost
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/metrics/core.py')
text = path.read_text()
for old, new in [('        with self._lock:\n            self._value += amount', '        value = self._value\n        self._value = value + float(amount)')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
