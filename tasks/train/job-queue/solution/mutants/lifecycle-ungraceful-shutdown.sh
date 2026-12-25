#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail lifecycle
# forge-mutant: requirement shutdown finishes cleanly and removes health
set -e
bash /solution/solve.sh
python3 - <<'MUT'
F = '/app/taskq/worker.py'
s = open(F).read()
def r(old, new):
    global s
    assert old in s, old[:60]
    s = s.replace(old, new, 1)
r('    def on_term(_signum, _frame):\n        draining["on"] = True\n        _write_health(ready=False, draining=True)', '    def on_term(_signum, _frame):\n        os._exit(0)')
open(F, 'w').write(s)
MUT
