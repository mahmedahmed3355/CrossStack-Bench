#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail batching
# forge-mutant: requirement a batch item gets the same prediction as alone
# Everything fixed except batching (sorted results, padding counted).
set -e
bash /solution/solve.sh inference api
