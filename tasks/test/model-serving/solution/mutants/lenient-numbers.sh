#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail api
# forge-mutant: requirement numeric strings get 422
# Numeric strings such as "1.5" are accepted as numbers.
set -e
bash /solution/solve.sh
sed -i 's/strict=True/strict=False/' /app/serving/main.py
grep -q 'strict=False' /app/serving/main.py
