#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail inference
# forge-mutant: requirement no autograd graph while serving
# Right numbers, but an autograd graph is built for every request.
set -e
bash /solution/solve.sh
sed -i '/@torch.inference_mode()/d' /app/serving/predict.py
! grep -q inference_mode /app/serving/predict.py
