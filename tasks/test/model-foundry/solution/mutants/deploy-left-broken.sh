#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail deploy
# forge-mutant: requirement start.sh and stop.sh start, supervise and stop everything
# Every area fixed except deploy: its tests must catch it, and the other areas must still pass.
set -e
bash /solution/solve.sh training registry jobs serving cache 
