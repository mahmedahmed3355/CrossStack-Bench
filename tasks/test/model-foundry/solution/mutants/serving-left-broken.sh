#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail serving
# forge-mutant: requirement every client gets its own scores, and new versions load without a restart
# Every area fixed except serving: its tests must catch it, and the other areas must still pass.
set -e
bash /solution/solve.sh training registry jobs cache deploy 
