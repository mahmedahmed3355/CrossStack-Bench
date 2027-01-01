#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# A numerically stable online logsumexp, the full block reduction, and ignore_index as any integer.
set -e
FILES="$(cd "$(dirname "$0")/.." && pwd)/files"
cp "$FILES/forward.cu.src" "/app/fusedxent/csrc/forward.cu"
