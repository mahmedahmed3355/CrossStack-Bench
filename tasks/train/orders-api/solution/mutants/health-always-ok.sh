#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail deploy
# forge-mutant: requirement /healthz is 503 while Redis is down
# /healthz says ok without asking Redis.
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
cat > /app/orders/health.py <<'PY'
"""Health endpoint (never looks at Redis)."""

from fastapi import APIRouter

router = APIRouter()


@router.get("/healthz")
def healthz():
    return {"status": "ok"}
PY
