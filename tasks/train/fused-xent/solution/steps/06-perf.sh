#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# One block per row and enough blocks for the backward pass.
set -e
FILES="$(cd "$(dirname "$0")/.." && pwd)/files"
cp "$FILES/launch.h.src" "/app/fusedxent/csrc/launch.h"
