#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail format
# forge-mutant: requirement labels() needs every label name
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/metrics/core.py')
text = path.read_text()
for old, new in [('if set(values) != set(self.labelnames):', 'if set(values) - set(self.labelnames):'), ('key = tuple(str(values[label]) for label in self.labelnames)', 'key = tuple(str(values.get(label, "")) for label in self.labelnames)')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
