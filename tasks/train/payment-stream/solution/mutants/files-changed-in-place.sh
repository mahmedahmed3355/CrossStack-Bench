#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail export
# forge-mutant: requirement a reader finds complete files at any moment
# Files are overwritten instead of replaced.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/export.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("    temporary = path.with_name(f\".{path.name}.{os.getpid()}.tmp\")\n","    temporary = path\n"); r("    os.replace(temporary, path)\n","")

open(F, 'w').write(s)
PY
