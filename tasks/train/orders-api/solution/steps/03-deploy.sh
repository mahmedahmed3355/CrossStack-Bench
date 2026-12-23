#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone deploy: one Redis port, wait for Redis, right module, real health check.
set -e

cat > /app/orders/health.py <<'EOF'
"""Health endpoint."""

import redis
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from orders import cache

router = APIRouter()


@router.get("/healthz")
def healthz():
    try:
        cache.client.ping()
    except redis.RedisError:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return {"status": "ok"}
EOF

cat > /app/deploy/service.env <<'EOF'
APP_PORT=8000
REDIS_HOST=127.0.0.1
REDIS_PORT=6380
CACHE_ENABLED=1
ORDERS_DATA=/app/data/orders.json
EOF

cat > /app/deploy/start.sh <<'EOF'
#!/bin/bash
# Start Redis and the orders API in the background.
# Logs go to logs/, process ids to run/.
set -eu
cd "$(dirname "$0")/.."

set -a
. deploy/service.env
set +a

mkdir -p logs run

nohup redis-server --port "$REDIS_PORT" --bind 127.0.0.1 --save "" --appendonly no --dir run \
    > logs/redis.log 2>&1 &
echo $! > run/redis.pid

for _ in $(seq 100); do
    if [ "$(redis-cli -p "$REDIS_PORT" ping 2>/dev/null)" = "PONG" ]; then
        ready=1
        break
    fi
    sleep 0.1
done
if [ -z "${ready:-}" ]; then
    echo "Redis did not start on port $REDIS_PORT, see logs/redis.log" >&2
    exit 1
fi

nohup python3 -m uvicorn orders.main:app --host 0.0.0.0 --port "$APP_PORT" \
    > logs/api.log 2>&1 &
echo $! > run/api.pid

echo "orders-api starting on port $APP_PORT"
EOF
