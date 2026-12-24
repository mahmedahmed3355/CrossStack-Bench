#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail export
# forge-mutant: requirement the files of the manifest before stay
# Whoever has just read the old manifest finds nothing.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/export.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("    if current:\n        keep |= {file[\"name\"] for file in current.get(\"files\", [])}\n","")

open(F, 'w').write(s)
PY
