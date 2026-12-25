#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail cache
# forge-mutant: requirement an entry is stale once its age reaches the ttl
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/views/cache.py')
text = path.read_text()
for old, new in [('if entry is not None and clock.now() - entry[1] < self.ttl:', 'if entry is not None and clock.now() - entry[1] <= self.ttl:')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
