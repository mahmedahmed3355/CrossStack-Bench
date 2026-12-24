#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail batching
# forge-mutant: requirement a batch is one forward pass
# A batch answered one window at a time.
set -e
bash /solution/solve.sh
cat > /app/serving/batching.py <<'PY'
"""One forward pass per window."""

from serving.predict import predict_one


def predict_batch(bundle, windows):
    return [predict_one(bundle, readings) for readings in windows]
PY
