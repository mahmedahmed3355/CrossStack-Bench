#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# softmax - one_hot with the right sign over every element, including the tail.
set -e
FILES="$(cd "$(dirname "$0")/.." && pwd)/files"
cp "$FILES/backward.cu.src" "/app/fusedxent/csrc/backward.cu"
