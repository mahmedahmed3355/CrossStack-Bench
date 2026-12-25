#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail cache
# forge-mutant: requirement a load in progress during clear is not stored
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/views/cache.py')
text = path.read_text()
for old, new in [('            self.entries.clear()\n            self.epoch += 1', '            self.entries.clear()')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
