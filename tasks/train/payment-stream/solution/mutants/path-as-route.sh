#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail telemetry
# forge-mutant: requirement the number of series stays small
# Every payment id makes a new series.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/telemetry/http.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("getattr(scope.get(\"route\"), \"path\", \"unmatched\")","scope[\"path\"]")

open(F, 'w').write(s)
PY
