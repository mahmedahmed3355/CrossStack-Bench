#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail training
# forge-mutant: requirement training is leak-free, keeps the best epoch and resumes exactly
# Every area fixed except training: its tests must catch it, and the other areas must still pass.
set -e
bash /solution/solve.sh registry jobs serving cache deploy 
