#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail windows
# forge-mutant: requirement an event counts once
# Events with a known id are added again.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/windows.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r(".rowcount == 0","  .rowcount == -5")

open(F, 'w').write(s)
PY
