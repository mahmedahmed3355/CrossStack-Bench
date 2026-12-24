#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail supervision
# forge-mutant: requirement the supervisor starts the service again
# The supervisor ends together with the service.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/deploy/supervise.sh")
text = path.read_text()
old, new = '    [ -e "$RUN/stop" ] && break\n    log "service ended', '    break\n    log "service ended'
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
