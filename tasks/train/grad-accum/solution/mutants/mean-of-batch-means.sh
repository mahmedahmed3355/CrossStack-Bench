#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail accumulation
# forge-mutant: requirement every sample has the same weight, also in a short last window
# Each batch's mean loss divided by accum_steps: a short last batch counts as much as a full one.
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
sed -i 's|(loss \* num_samples).backward()|(loss / self.accum_steps).backward()|; s|parameter.grad /= self._samples|pass|' /app/trainer/accumulate.py
grep -q 'loss / self.accum_steps' /app/trainer/accumulate.py
