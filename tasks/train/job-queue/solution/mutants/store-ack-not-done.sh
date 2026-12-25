#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail store
# forge-mutant: requirement the newest event wins when rebuilding a job
set -e
bash /solution/solve.sh
python3 - <<'MUT'
F = '/app/taskq/store.py'
s = open(F).read()
def r(old, new):
    global s
    assert old in s, old[:60]
    s = s.replace(old, new, 1)
r('    elif event["type"] == "ack":\n        job["state"] = "done"', '    elif event["type"] == "ack":\n        pass')
open(F, 'w').write(s)
MUT
