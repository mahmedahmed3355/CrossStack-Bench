#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail tokens
# forge-mutant: requirement a read waits for the view to reach min_lsn
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/views/tokens.py')
text = path.read_text()
for old, new in [('        time.sleep(0.002)', '        raise StaleRead(f"the view is at {view.applied_lsn}")')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
