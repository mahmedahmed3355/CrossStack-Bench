#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail aggregate
# forge-mutant: requirement a change older than the order's last applied change is ignored
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/views/aggregate.py')
text = path.read_text()
for old, new in [('                if last_lsn is not None and lsn <= last_lsn:\n                    continue                            # a duplicate, or older than what is applied\n', '')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
