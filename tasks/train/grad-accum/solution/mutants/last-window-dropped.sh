#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail accumulation
# forge-mutant: requirement the last window of an epoch is applied
# An epoch's leftover batches never make an update of their own.
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
sed -i 's|updated = last or self._batches == self.accum_steps|updated = self._batches == self.accum_steps|' /app/trainer/accumulate.py
grep -q '^        updated = self._batches == self.accum_steps' /app/trainer/accumulate.py
