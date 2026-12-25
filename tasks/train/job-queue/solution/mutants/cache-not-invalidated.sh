#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail cache
# forge-mutant: requirement a change invalidates the cached status
set -e
bash /solution/solve.sh
python3 - <<'MUT'
F = '/app/taskq/cache.py'
s = open(F).read()
def r(old, new):
    global s
    assert old in s, old[:60]
    s = s.replace(old, new, 1)
r('    def invalidate(self, job_id: str) -> None:\n        self._entries.pop(job_id, None)', '    def invalidate(self, job_id: str) -> None:\n        pass')
open(F, 'w').write(s)
MUT
