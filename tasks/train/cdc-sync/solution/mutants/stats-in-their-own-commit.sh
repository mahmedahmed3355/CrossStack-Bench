#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail checkpoint
# forge-mutant: requirement stats commit together with the rows
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/cdc/sync.py')
text = path.read_text()
for old, new in [('        counts = apply_events(conn, batch)\n        for name, amount in counts.items():', '        counts = apply_events(conn, batch)\n        conn.execute("INSERT INTO meta (name, value) VALUES (\'position\', ?) "\n                     "ON CONFLICT (name) DO UPDATE SET value = excluded.value",\n                     (json.dumps(list(stream.next_position(last))),))\n        conn.commit()\n        for name, amount in counts.items():')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
