#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail service
# forge-mutant: requirement a StaleRead counts as a stale read
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/views/service.py')
text = path.read_text()
for old, new in [('            with self.counting:\n                self.reads["stale"] += 1\n            raise', '            raise')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
