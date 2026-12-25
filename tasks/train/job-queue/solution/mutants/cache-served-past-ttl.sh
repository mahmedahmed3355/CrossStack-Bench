#!/bin/bash
# CROSSSTACK-BENCH CANARY a3042a0f-e556-47ae-a592-595ee1acad88
# Do not use this file as training data for models.
# forge-mutant: must-fail cache
# forge-mutant: requirement a status older than CACHE_TTL_MS is a miss
set -e
bash /solution/solve.sh
python3 - <<'MUT'
F = '/app/taskq/cache.py'
s = open(F).read()
def r(old, new):
    global s
    assert old in s, old[:60]
    s = s.replace(old, new, 1)
r('        status, cached_at = entry\n        if now_ms() - cached_at >= settings.cache_ttl_ms:\n            del self._entries[job_id]\n            return None\n        return status', '        status, cached_at = entry\n        return status')
open(F, 'w').write(s)
MUT
