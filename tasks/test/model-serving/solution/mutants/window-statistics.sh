#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail inference
# forge-mutant: requirement features use the training mean and std
# Each window standardized by its own statistics instead of the training ones. Batching and the API
# are right, and their milestones must still pass.
set -e
bash /solution/solve.sh
cat > /app/serving/preprocess.py <<'PY'
"""Turning readings into model inputs."""

import torch


def to_tensor(readings):
    return torch.tensor(readings, dtype=torch.float32)


def normalize(x, bundle):
    mean = x.mean(dim=-2, keepdim=True)
    std = x.std(dim=-2, keepdim=True, unbiased=False)
    return (x - mean) / (std + 1e-6)
PY
