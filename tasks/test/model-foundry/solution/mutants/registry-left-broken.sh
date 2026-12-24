#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail registry
# forge-mutant: requirement concurrent publishing, rollback and the registry commands
# Every area fixed except registry: its tests must catch it, and the other areas must still pass.
set -e
bash /solution/solve.sh training jobs serving cache deploy 
