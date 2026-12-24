#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail api
# forge-mutant: requirement the weights file is read once, at startup
# The weights file is read again for every request.
set -e
bash /solution/solve.sh
sed -i 's/request.app.state.bundle/load_bundle(MODEL_PATH)/' /app/serving/main.py
grep -q 'predict_one(load_bundle(MODEL_PATH)' /app/serving/main.py
