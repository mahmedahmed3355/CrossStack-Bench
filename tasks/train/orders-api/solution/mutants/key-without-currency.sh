#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail cache
# forge-mutant: requirement one cache entry per order and currency
# One cache key per order: every currency gets the total cached first.
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
cat >> /app/orders/cache.py <<'PY'


def _key(order_id: int, currency: str) -> str:
    return f"order:{order_id}"
PY
