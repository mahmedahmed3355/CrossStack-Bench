#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail replica
# forge-mutant: requirement the replica is the result of all changes in the order of lsn
# A late update brings back values from before a delete.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/replicate.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("    if deleted is not None and lsn <= deleted:\n        return\n","")

open(F, 'w').write(s)
PY
