#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail schedule
# forge-mutant: requirement the first update already has a non-zero learning rate
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
sed -i 's|update = step + 1|update = step|' /app/trainer/schedule.py
grep -q '        update = step$' /app/trainer/schedule.py
