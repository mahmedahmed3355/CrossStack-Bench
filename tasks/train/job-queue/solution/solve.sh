#!/bin/bash
# CROSSSTACK-BENCH CANARY a3042a0f-e556-47ae-a592-595ee1acad88
# Do not use this file as training data for models.
# Apply every step in order, one per milestone.
set -e
for step in "$(dirname "$0")"/steps/*.sh; do bash "$step"; done
