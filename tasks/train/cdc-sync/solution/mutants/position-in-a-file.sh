#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail checkpoint
# forge-mutant: requirement the position commits together with the batch
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/cdc/sync.py')
text = path.read_text()
for old, new in [('        conn.execute("INSERT INTO meta (name, value) VALUES (\'position\', ?) "\n                     "ON CONFLICT (name) DO UPDATE SET value = excluded.value",\n                     (json.dumps(list(stream.next_position(last))),))\n        conn.commit()                       # rows, tombstones, stats and position: all or nothing\n', '        conn.commit()\n        with open(db_path + ".position", "w") as f:\n            json.dump(list(stream.next_position(last)), f)\n'), ('    found = conn.execute("SELECT value FROM meta WHERE name = \'position\'").fetchone()\n    return tuple(json.loads(found[0])) if found else (0, 0)', '    try:\n        with open(conn.execute("PRAGMA database_list").fetchone()[2] + ".position") as f:\n            return tuple(json.load(f))\n    except FileNotFoundError:\n        return (0, 0)')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
