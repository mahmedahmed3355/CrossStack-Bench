#!/bin/bash
# CROSSSTACK-BENCH CANARY a3042a0f-e556-47ae-a592-595ee1acad88
# Do not use this file as training data for models.
# forge-mutant: must-fail api
# forge-mutant: requirement a listing never returns a job twice
set -e
bash /solution/solve.sh
python3 - <<'MUT'
F = '/app/taskq/api/main.py'
s = open(F).read()
def r(old, new):
    global s
    assert old in s, old[:60]
    s = s.replace(old, new, 1)
r('        jobs = [job for job in jobs if job["id"] > after]', '        jobs = [job for job in jobs if job["id"] >= after]')
open(F, 'w').write(s)
MUT
