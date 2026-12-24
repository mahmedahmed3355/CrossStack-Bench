#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail recovery
# forge-mutant: requirement a restart replaces all workers
# Starts only the lost worker again; the others stay in a broken group.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/elastic/launch.py")
text = path.read_text()
edits = [
    ('                if reason := failure(workers, folder, started, args):\n                    return reason\n',
     '                for rank, worker in enumerate(workers):\n                    if worker.poll():\n                        workers[rank] = start_worker(args.command, rank, world, port, restarts + 1, folder)\n                if reason := failure(workers, folder, started, args):\n                    return reason\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
