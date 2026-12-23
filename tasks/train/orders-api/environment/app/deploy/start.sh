#!/bin/bash
# Start Redis and the orders API in the background.
# Logs go to logs/, process ids to run/.
set -eu
cd "$(dirname "$0")/.."

set -a
. deploy/service.env
set +a

mkdir -p logs run

nohup redis-server --port 6379 --bind 127.0.0.1 --save "" --appendonly no --dir run \
    > logs/redis.log 2>&1 &
echo $! > run/redis.pid

nohup python3 -m uvicorn orders.app:app --host 0.0.0.0 --port "$APP_PORT" \
    > logs/api.log 2>&1 &
echo $! > run/api.pid

echo "orders-api starting on port $APP_PORT"
