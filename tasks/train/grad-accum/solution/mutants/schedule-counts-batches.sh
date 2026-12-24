#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail schedule
# forge-mutant: requirement the schedule is as long as the number of updates, not batches
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
sed -i 's|config.epochs \* updates_per_epoch|config.epochs * batches_per_epoch|' /app/trainer/loop.py
grep -q 'config.epochs \* batches_per_epoch' /app/trainer/loop.py
