#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail watch
# forge-mutant: requirement one bad job does not stop the others
# Tries the same job until it works.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/controller/main.py")
text = path.read_text()
edits = [
    ('            try:\n                if seconds := handle(kube, key):\n                    work.add_later(key, seconds)\n            except Exception as error:      # one bad job must not stop the others\n                log.warning("reconciling %s/%s: %s", *key, error)\n                work.add_later(key, RETRY_SECONDS)\n',
     '            while True:\n                try:\n                    if seconds := handle(kube, key):\n                        work.add_later(key, seconds)\n                    break\n                except Exception as error:\n                    log.warning("reconciling %s/%s: %s", *key, error)\n                    time.sleep(RETRY_SECONDS)\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
