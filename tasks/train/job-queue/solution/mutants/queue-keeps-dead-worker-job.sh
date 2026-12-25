#!/bin/bash
# CROSSSTACK-BENCH CANARY a3042a0f-e556-47ae-a592-595ee1acad88
# Do not use this file as training data for models.
# forge-mutant: must-fail queue
# forge-mutant: requirement an expired lease makes the job claimable again
set -e
bash /solution/solve.sh
python3 - <<'MUT'
F = '/app/taskq/queue.py'
s = open(F).read()
def r(old, new):
    global s
    assert old in s, old[:60]
    s = s.replace(old, new, 1)
r('    if job["state"] == "ready":\n        return True\n    return job["state"] == "leased" and job.get("lease_until", 0) <= now', '    return job["state"] == "ready"')
open(F, 'w').write(s)
MUT
