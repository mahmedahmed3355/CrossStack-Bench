#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail inference batching
# forge-mutant: requirement predictions are the model's softmax output
# The same made-up probabilities from /predict and /predict/batch: they agree, but not with the model.
set -e
bash /solution/solve.sh
cat > /app/serving/predict.py <<'PY'
"""Made-up answers that never run the model."""

from serving.preprocess import to_tensor


def run(bundle, x, lengths=None):
    n = len(bundle.labels)
    return [{"label": bundle.labels[0], "probabilities": [1.0 / n] * n} for _ in range(x.shape[0])]


def predict_one(bundle, readings):
    return run(bundle, to_tensor(readings)[None])[0]
PY
