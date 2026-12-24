#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail coalescing
# forge-mutant: requirement requests that are not identical do not wait for each other
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/gateway/flight.py')
text = path.read_text()
for old, new in [('        if request.method not in ("GET", "HEAD"):\n            return fn()\n', '        if request.method not in ("GET", "HEAD"):\n            return fn()\n        with _EVERYTHING:\n            return self._run(route, request, fn)\n\n    def _run(self, route, request, fn):\n'), ('import threading\n', 'import threading\n\n_EVERYTHING = threading.Lock()\n')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
