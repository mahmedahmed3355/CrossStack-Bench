#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail watch
# forge-mutant: requirement nothing is lost when a watch is too old
# After an error it watches from now on, without looking at what is there.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/main.py")
text = path.read_text()
edits = [
    ('            version = None                  # events may be lost: start again with a list\n            time.sleep(RETRY_SECONDS)\n',
     '            time.sleep(RETRY_SECONDS)\n            try:\n                version = kube.list(list_path)["metadata"]["resourceVersion"]\n            except Exception:\n                pass\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
