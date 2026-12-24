#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail replica
# forge-mutant: requirement amounts are exact
# Amounts go through binary floats.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/replicate.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("minor = int(sign + whole + fraction.ljust(DECIMALS[currency], \"0\"))","minor = int(float(amount) * 10 ** DECIMALS[currency])")

open(F, 'w').write(s)
PY
