#!/bin/bash
# CROSSSTACK-BENCH CANARY a3042a0f-e556-47ae-a592-595ee1acad88
# Do not use this file as training data for models.
# forge-mutant: must-fail dedup
# forge-mutant: requirement an expired key makes a new job
set -e
bash /solution/solve.sh
python3 - <<'MUT'
F = '/app/taskq/keys.py'
s = open(F).read()
def r(old, new):
    global s
    assert old in s, old[:60]
    s = s.replace(old, new, 1)
r('        if row is not None and now - row[1] < settings.key_ttl_ms:', '        if row is not None:')
open(F, 'w').write(s)
MUT
