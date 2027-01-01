#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# A single-block, atomic-free reduction on the caller's stream.
set -e
FILES="$(cd "$(dirname "$0")/.." && pwd)/files"
cp "$FILES/reduce.cu.src" "/app/fusedxent/csrc/reduce.cu"
