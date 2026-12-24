#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail replica
# forge-mutant: requirement offsets always fit the other tables
# The events are committed before the offset.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/replicate.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("        if records:\n            db.execute(\n                \"INSERT OR","        db.execute(\"COMMIT\"); time.sleep(0.002); db.execute(\"BEGIN IMMEDIATE\")\n        if records:\n            db.execute(\n                \"INSERT OR")

open(F, 'w').write(s)
PY
