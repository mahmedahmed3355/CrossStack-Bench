#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail telemetry
# forge-mutant: requirement a counter that is reset starts again at 0
# The rate becomes negative when a service restarts.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/alerts.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("after - before if after >= before else after","after - before")

open(F, 'w').write(s)
PY
