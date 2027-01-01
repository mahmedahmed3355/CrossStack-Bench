#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Register the operators for CUDA, launch backward with the right shape, and build every source.
set -e
FILES="$(cd "$(dirname "$0")/.." && pwd)/files"
cp "$FILES/ops.cpp.src" "/app/fusedxent/csrc/ops.cpp"
cp "$FILES/_build.py.src" "/app/fusedxent/_build.py"
