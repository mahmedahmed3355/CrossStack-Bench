#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail api
# forge-mutant: requirement a cursor that was altered is a 400
# The signature of a cursor is not checked.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/api/payments.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("hmac.compare_digest(signature, sign(payload))","True")

open(F, 'w').write(s)
PY
