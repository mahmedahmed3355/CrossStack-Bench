#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail log
# forge-mutant: requirement damage in the middle of a log is an error
# A wrong CRC ends the reading silently, wherever it is.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/log.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("not newest or end < len(data)","False")

open(F, 'w').write(s)
PY
