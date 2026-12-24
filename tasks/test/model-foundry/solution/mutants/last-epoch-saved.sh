#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail training
# forge-mutant: requirement model.pt holds the weights of the best epoch
set -e
bash /solution/solve.sh
sed -i 's|if val_loss < best\["val_loss"\]:|if True:|' /app/foundry/training/trainer.py
grep -q '        if True:' /app/foundry/training/trainer.py
