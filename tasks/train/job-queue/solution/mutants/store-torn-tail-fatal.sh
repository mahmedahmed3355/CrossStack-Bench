#!/bin/bash
# CROSSSTACK-BENCH CANARY a3042a0f-e556-47ae-a592-595ee1acad88
# Do not use this file as training data for models.
# forge-mutant: must-fail store
# forge-mutant: requirement a half-written tail record is tolerated, not an error
set -e
bash /solution/solve.sh
python3 - <<'MUT'
F = '/app/taskq/store.py'
s = open(F).read()
def r(old, new):
    global s
    assert old in s, old[:60]
    s = s.replace(old, new, 1)
r('    return reason == "short" or (reason == "crc" and end == data_len)', '    return False')
open(F, 'w').write(s)
MUT
