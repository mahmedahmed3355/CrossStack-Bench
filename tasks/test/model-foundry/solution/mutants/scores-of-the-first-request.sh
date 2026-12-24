#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail serving
# forge-mutant: requirement in a shared batch, every request gets its own rows' scores
set -e
bash /solution/solve.sh
sed -i 's|future.set_result(scores\[start:start + len(vectors)\])|future.set_result(scores[:len(vectors)])|' /app/foundry/serving/batcher.py
grep -q 'scores\[:len(vectors)\]' /app/foundry/serving/batcher.py
