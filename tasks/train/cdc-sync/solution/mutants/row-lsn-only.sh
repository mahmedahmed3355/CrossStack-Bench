#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail deletes
# forge-mutant: requirement latest_lsn looks at tombstones too
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/cdc/tombstones.py')
text = path.read_text()
for old, new in [('    tomb = conn.execute("SELECT lsn FROM tombstones WHERE key = ?", (key,)).fetchone()', '    tomb = None')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
