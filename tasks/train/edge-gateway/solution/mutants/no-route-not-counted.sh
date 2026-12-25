#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail telemetry
# forge-mutant: requirement requests without a route count as route none
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/gateway/telemetry.py')
text = path.read_text()
for old, new in [('            self.requests[("none" if route is None else route, int(code))] += 1', '            if route is not None:\n                self.requests[(route, int(code))] += 1')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
