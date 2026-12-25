#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail caching
# forge-mutant: requirement a client's Cache-Control: no-cache skips fresh entries
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/gateway/cache.py')
text = path.read_text()
for old, new in [('no_cache = "no-cache" in cache_control(request.header("cache-control"))', 'no_cache = False')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
