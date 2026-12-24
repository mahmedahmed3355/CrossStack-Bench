#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail readiness
# forge-mutant: requirement start.sh exits with 0 only when /ready answers 200
# A fixed wait instead of asking the service.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/deploy/start.sh")
text = path.read_text()
old, new = 'deadline=$(($(date +%s%N) / 1000000 + START_TIMEOUT * 1000))\nuntil curl -fs -o /dev/null --max-time 2 "http://127.0.0.1:$SERVICE_PORT/ready"; do\n    if [ -n "${supervisor:-}" ] && ! alive "$supervisor"; then\n        fail "the supervisor ended"\n    fi\n    if [ $(($(date +%s%N) / 1000000)) -ge "$deadline" ]; then\n        fail "not ready after $START_TIMEOUT seconds"\n    fi\n    sleep 0.1\ndone\n', 'sleep 2\n'
assert old in text
text = text.replace(old, new)
path.write_text(text)
PY
