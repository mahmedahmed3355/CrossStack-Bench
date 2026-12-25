#!/bin/bash
# CROSSSTACK-BENCH CANARY a3042a0f-e556-47ae-a592-595ee1acad88
# Do not use this file as training data for models.
# forge-mutant: must-fail api
# forge-mutant: requirement claim with nothing claimable is a 204
set -e
bash /solution/solve.sh
python3 - <<'MUT'
F = '/app/taskq/api/main.py'
s = open(F).read()
def r(old, new):
    global s
    assert old in s, old[:60]
    s = s.replace(old, new, 1)
r('    if result is None:\n        return Response(status_code=204)', '    if result is None:\n        return {"id": None}')
open(F, 'w').write(s)
MUT
