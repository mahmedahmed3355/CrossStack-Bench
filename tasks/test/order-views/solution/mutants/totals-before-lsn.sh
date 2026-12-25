#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail tokens
# forge-mutant: requirement the LSN is recorded before the totals are read
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/views/tokens.py')
text = path.read_text()
for old, new in [('        lsn = view.applied_lsn                    # first: the totals read next are at least this new\n        return {"lsn": lsn, "totals": view.get(customer)}', '        totals = view.get(customer)\n        return {"lsn": view.applied_lsn, "totals": totals}')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
