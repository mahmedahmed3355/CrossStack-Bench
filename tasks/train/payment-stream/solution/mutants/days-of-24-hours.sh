#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail export
# forge-mutant: requirement a day can have 23 or 25 hours
# Every day ends 24 hours after it began.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/export.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("day_start(day), day_start(day + timedelta(days=1))","day_start(day), day_start(day) + 86400000")

open(F, 'w').write(s)
PY
