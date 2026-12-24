#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail api
# forge-mutant: requirement a large body is a 413 also without an announced size
# Only Content-Length is checked.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/api/events.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("    async for chunk in request.stream():\n        body += chunk\n        if len(body) > MAX_BODY:\n","    if int(request.headers.get(\"content-length\", 0)) > MAX_BODY:\n        raise HTTPException(413)\n    async for chunk in request.stream():\n        body += chunk\n        if False:\n")

open(F, 'w').write(s)
PY
