#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail resume
# forge-mutant: requirement only rank 0 writes files
# All workers write the same checkpoint files.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/elastic/train.py")
text = path.read_text()
edits = [
    ('            done = step + 1\n            if done % args.save_every == 0 or done == total:\n                state = {"step": done, "model": model.module.state_dict(), "optimizer": optimizer.state_dict()}\n                save(args.out / "checkpoints", state)\n',
     '        done = step + 1\n        if done % args.save_every == 0 or done == total:\n            state = {"step": done, "model": model.module.state_dict(), "optimizer": optimizer.state_dict()}\n            save(args.out / "checkpoints", state)\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
