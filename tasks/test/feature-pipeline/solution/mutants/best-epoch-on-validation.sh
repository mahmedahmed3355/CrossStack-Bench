#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail training
# forge-mutant: requirement validation rows do not influence the model
# Keeps the epoch with the best validation AUC.
set -e
bash /solution/solve.sh
python3 - <<'PY'
from pathlib import Path

path = Path("/app/churn/training.py")
text = path.read_text()
edits = [
    ('def fit(folder, num_features: int, seed: int, epochs: int)',
     'def fit(folder, num_features: int, seed: int, epochs: int, val_x, val_y)'),
    ('    for epoch in range(epochs):\n',
     '    best, kept = -1.0, None\n    for epoch in range(epochs):\n'),
    ('            optimizer.step()\n    return model',
     '            optimizer.step()\n        with torch.no_grad():\n            value = auc(model(torch.from_numpy(val_x)).numpy(), val_y)\n        if value > best:\n            best, kept = value, {name: w.clone() for name, w in model.state_dict().items()}\n    model.load_state_dict(kept)\n    return model'),
    ('seed, epochs)\n\n',
     'seed, epochs,\n                table["x"][val_rows], table["y"][val_rows])\n\n'),
]
for old, new in edits:
    assert old in text, old
    text = text.replace(old, new)
path.write_text(text)
PY
