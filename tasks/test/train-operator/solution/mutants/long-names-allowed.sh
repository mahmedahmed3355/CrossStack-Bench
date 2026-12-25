#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail api
# forge-mutant: requirement names that do not fit into host names are refused
# The name is not checked.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/deploy/crd.yaml")
text = path.read_text()
edits = [
    ('            - rule: self.metadata.name.matches(',
     '            - rule: size(self.metadata.name) > 0 || self.metadata.name.matches('),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
