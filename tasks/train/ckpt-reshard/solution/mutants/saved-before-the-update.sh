#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail resume
# forge-mutant: requirement the checkpoint after N updates holds the parameters after N updates
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
python3 - <<'PY'
from pathlib import Path
path = Path('/app/shardtrain/train.py')
text = path.read_text()
for old, new in [('        params = optimizer.step(params, grad)\n        done = step + 1\n        if done % every == 0 or done == steps:\n            checkpoint.save(root, done, params, optimizer.state())', '        done = step + 1\n        if done % every == 0 or done == steps:\n            state = optimizer.state()\n            state["adam_step"] = done\n            checkpoint.save(root, done, params, state)\n        params = optimizer.step(params, grad)')]:
    assert text.count(old) == 1, "the mutant no longer applies"
    text = text.replace(old, new)
path.write_text(text)
PY
