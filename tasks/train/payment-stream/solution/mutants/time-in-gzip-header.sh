#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail export
# forge-mutant: requirement the same content gives the same bytes
# gzip writes the current time into every file.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/export.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("6, mtime=0","6")

open(F, 'w').write(s)
PY
