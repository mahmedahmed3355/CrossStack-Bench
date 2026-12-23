#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Apply every step in order, one per milestone.
set -e
for step in "$(dirname "$0")"/steps/*.sh; do bash "$step"; done
