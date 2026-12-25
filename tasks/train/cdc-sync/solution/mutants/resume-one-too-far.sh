#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail checkpoint
# forge-mutant: requirement a restart continues right after the last applied event
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/cdc/sync.py')
text = path.read_text()
for old, new in [('(json.dumps(list(stream.next_position(last))),))', '(json.dumps(list(stream.next_position(stream.next_position(last)))),))')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
