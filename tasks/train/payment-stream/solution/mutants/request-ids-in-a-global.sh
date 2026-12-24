#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail telemetry
# forge-mutant: requirement log lines have the ids of their own request
# Simultaneous requests overwrite the ids of each other.
set -e
bash /solution/solve.sh
python3 - <<'PY'
F = '/app/ledger/telemetry/logs.py'
s = open(F).read()

def r(old, new):
    global s
    assert old in s, old
    s = s.replace(old, new)

r("context: ContextVar[dict] = ContextVar(\"request\", default={})","class G:\n    v = {}\n    def set(self, v): self.v = v\n    def get(self): return self.v\n    def reset(self, t): self.v = {}\ncontext = G()")

open(F, 'w').write(s)
PY
