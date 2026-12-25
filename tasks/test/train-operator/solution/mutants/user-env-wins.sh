#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail gang
# forge-mutant: requirement env cannot replace the variables of the operator
# The variables of the user come last.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/resources.py")
text = path.read_text()
edits = [
    ('[item for item in spec.get("env", []) if item["name"] not in env]',
     'spec.get("env", [])'),
    ('user_env + [{"name": name, "value": str(value)} for name, value in env.items()]',
     '[{"name": name, "value": str(value)} for name, value in env.items()] + user_env'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
