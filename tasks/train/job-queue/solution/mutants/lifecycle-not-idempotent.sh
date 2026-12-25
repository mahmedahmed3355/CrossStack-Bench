#!/bin/bash
# CROSSSTACK-BENCH CANARY a3042a0f-e556-47ae-a592-595ee1acad88
# Do not use this file as training data for models.
# forge-mutant: must-fail lifecycle
# forge-mutant: requirement a job already in done.log is not recorded again
set -e
bash /solution/solve.sh
python3 - <<'MUT'
F = '/app/taskq/worker.py'
s = open(F).read()
def r(old, new):
    global s
    assert old in s, old[:60]
    s = s.replace(old, new, 1)
r('            if job["id"] not in done:', '            if job["id"] not in set():')
open(F, 'w').write(s)
MUT
