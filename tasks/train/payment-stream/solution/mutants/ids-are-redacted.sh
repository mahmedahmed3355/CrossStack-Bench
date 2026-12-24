#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail telemetry
# forge-mutant: requirement ids are written unchanged
# An id that looks like a card number is replaced, and nobody finds the line.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/telemetry/logs.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("**redact(entry), **context.get()}","**redact({**entry, **context.get()})}")

open(F, 'w').write(s)
PY
