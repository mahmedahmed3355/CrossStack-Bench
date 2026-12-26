#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail api
# forge-mutant: requirement minWorkers cannot be higher than workers
# The schema only checks single fields.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/deploy/crd.yaml")
text = path.read_text()
edits = [
    ('              x-kubernetes-validations:\n                - rule: "!has(self.minWorkers) || self.minWorkers <= self.workers"\n                  message: minWorkers cannot be higher than workers\n',
     ''),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
