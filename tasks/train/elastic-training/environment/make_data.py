"""Makes /app/data/train.npz from FORGE_SEED."""

import os

import numpy as np

rng = np.random.default_rng(int(os.environ.get("FORGE_SEED", "0")))
rows = int(rng.integers(1500, 2500))
x = rng.normal(size=(rows, 8))
y = np.sin(x[:, 0]) + x[:, 1] * x[:, 2] - 0.5 * x[:, 3] + rng.normal(0, 0.1, rows)
np.savez("/app/data/train.npz", x=x, y=y)
os.chown("/app/data/train.npz", 1000, 1000)
