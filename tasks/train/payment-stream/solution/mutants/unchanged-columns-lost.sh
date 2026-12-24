#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail replica
# forge-mutant: requirement an older event still counts for columns a newer one did not have
# Events older than the row are skipped as a whole.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/replicate.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("    if deleted is not None and lsn <= deleted:\n","    if (deleted is not None and lsn <= deleted) or (changed is not None and lsn < changed):\n")

open(F, 'w').write(s)
PY
