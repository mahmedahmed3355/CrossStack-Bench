#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail api
# forge-mutant: requirement equal requests at the same moment are stored once
# Two equal requests both find that the key is new.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/api/events.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("        db.execute(\"BEGIN IMMEDIATE\")\n        db.execute(\"CREATE","        db.execute(\"BEGIN\")\n        db.execute(\"CREATE"); r("        answer = append_all(events)\n        db.execute(\"INSERT INTO requests","        answer = append_all(events)\n        time.sleep(0.05)\n        db.execute(\"INSERT OR IGNORE INTO requests")

open(F, 'w').write(s)
PY
