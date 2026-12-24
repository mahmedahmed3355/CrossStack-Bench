#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail cache
# forge-mutant: requirement an update invalidates the order's cached totals
# An update leaves the old totals in Redis.
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
cat >> /app/orders/cache.py <<'PY'


def forget(order_id: int) -> None:
    return None
PY
