#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Contiguous inputs, grad_output honoured, no PyTorch fallback, padding ignored.
set -e
FILES="$(cd "$(dirname "$0")/.." && pwd)/files"
cp "$FILES/function.py.src" "/app/fusedxent/function.py"
cp "$FILES/step.py.src" "/app/train/step.py"
