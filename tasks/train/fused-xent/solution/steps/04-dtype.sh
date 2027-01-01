#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# float accumulation for half, round-to-nearest stores for bfloat16.
set -e
FILES="$(cd "$(dirname "$0")/.." && pwd)/files"
cp "$FILES/accum.cuh.src" "/app/fusedxent/csrc/accum.cuh"
