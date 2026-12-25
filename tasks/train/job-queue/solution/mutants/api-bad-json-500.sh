#!/bin/bash
# CROSSSTACK-BENCH CANARY a3042a0f-e556-47ae-a592-595ee1acad88
# Do not use this file as training data for models.
# forge-mutant: must-fail api
# forge-mutant: requirement a wrong request is a 400, never a 500
set -e
bash /solution/solve.sh
python3 - <<'MUT'
F = '/app/taskq/api/main.py'
s = open(F).read()
def r(old, new):
    global s
    assert old in s, old[:60]
    s = s.replace(old, new, 1)
r('    try:\n        value = json.loads(raw)\n    except json.JSONDecodeError:\n        raise BadRequest("body is not JSON")', '    value = json.loads(raw)')
open(F, 'w').write(s)
MUT
