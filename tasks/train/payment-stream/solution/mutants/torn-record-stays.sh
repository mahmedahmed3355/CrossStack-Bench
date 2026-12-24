#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail log
# forge-mutant: requirement the next append removes an incomplete record
# New records are written after the remains of a killed writer.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/log.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("            os.truncate(path, segment.size)\n","            pass\n")

open(F, 'w').write(s)
PY
