"""Makes the training data in /app/data from FORGE_SEED."""

import os
from pathlib import Path

import numpy as np

rng = np.random.default_rng(int(os.environ.get("FORGE_SEED", "0")))
folder = Path("/app/data")
folder.mkdir(exist_ok=True)
for name, rows in (("train", int(rng.integers(1500, 2500))), ("val", int(rng.integers(300, 500)))):
    x = rng.normal(size=(rows, 6))
    y = np.sin(x[:, 0]) + x[:, 1] * x[:, 2] + rng.normal(0, 0.1, rows)
    np.savez(folder / f"{name}.npz", x=x, y=y)
for path in (folder, *folder.iterdir()):
    os.chown(path, 1000, 1000)
