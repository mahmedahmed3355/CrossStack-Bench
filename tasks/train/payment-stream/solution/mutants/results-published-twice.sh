#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail windows
# forge-mutant: requirement exactly one record for every final window
# After a crash between append and commit the results are appended again.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/windows.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("        self.find_published()\n","")

open(F, 'w').write(s)
PY
