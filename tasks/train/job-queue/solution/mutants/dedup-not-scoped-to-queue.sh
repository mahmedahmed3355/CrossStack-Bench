#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail dedup
# forge-mutant: requirement a key belongs to its queue
set -e
bash /solution/solve.sh
python3 - <<'MUT'
F = '/app/taskq/keys.py'
s = open(F).read()
def r(old, new):
    global s
    assert old in s, old[:60]
    s = s.replace(old, new, 1)
r('"SELECT id, enqueued_at FROM keys WHERE queue = ? AND key = ?", (queue, key)', '"SELECT id, enqueued_at FROM keys WHERE key = ?", (key,)')
open(F, 'w').write(s)
MUT
