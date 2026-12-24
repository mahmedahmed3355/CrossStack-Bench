#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail jobs
# forge-mutant: requirement jobs survive dead workers, retry, use priorities and can be cancelled
# Every area fixed except jobs: its tests must catch it, and the other areas must still pass.
set -e
bash /solution/solve.sh training registry serving cache deploy 
