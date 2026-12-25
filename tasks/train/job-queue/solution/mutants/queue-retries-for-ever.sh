#!/bin/bash
# CROSSSTACK-BENCH CANARY a3042a0f-e556-47ae-a592-595ee1acad88
# Do not use this file as training data for models.
# forge-mutant: must-fail queue
# forge-mutant: requirement a job past MAX_ATTEMPTS goes to dead
set -e
bash /solution/solve.sh
python3 - <<'MUT'
F = '/app/taskq/queue.py'
s = open(F).read()
def r(old, new):
    global s
    assert old in s, old[:60]
    s = s.replace(old, new, 1)
r('        if job["attempts"] >= settings.max_attempts:\n            new_state, available = "dead", now\n        else:\n            delay = settings.retry_backoff_ms * (2 ** (job["attempts"] - 1))\n            new_state, available = "ready", now + delay', '        delay = settings.retry_backoff_ms * (2 ** (job["attempts"] - 1))\n        new_state, available = "ready", now + delay')
open(F, 'w').write(s)
MUT
