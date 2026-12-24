#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail windows
# forge-mutant: requirement every partition has its own clock
# What is late depends on the order in which partitions are read.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/windows.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("clock = self.value(\"SELECT time FROM clocks WHERE partition = ?\", partition)","clock = self.value(\"SELECT max(time) FROM clocks\")")

open(F, 'w').write(s)
PY
