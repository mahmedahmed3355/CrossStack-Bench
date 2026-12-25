#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail service
# forge-mutant: requirement seen_lsn includes the LSNs of the events
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path
path = Path('/app/views/service.py')
text = path.read_text()
for old, new in [('self.seen_lsn = max([self.seen_lsn, through_lsn] + [e["lsn"] for e in events])', 'self.seen_lsn = max(self.seen_lsn, through_lsn)')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
