#!/bin/bash
# Start Redis, the API and the workers. See docs/DEPLOY.md.
cd "$(dirname "$0")/.."

set -a
. deploy/foundry.env
set +a

mkdir -p "$DATA_DIR/run" "$DATA_DIR/logs"

start() {
    name=$1
    shift
    if [ -f "$DATA_DIR/run/$name.pid" ]; then
        echo "$name is already running"
        return
    fi
    nohup "$@" > "$DATA_DIR/logs/$name.log" 2>&1 &
    echo $! > "$DATA_DIR/run/$name.pid"
}

start redis redis-server --port "$REDIS_PORT" --bind 127.0.0.1 --save "" --appendonly no
start api python3 -m uvicorn foundry.api.main:app --host 0.0.0.0 --port "$API_PORT"
start worker-1 python3 -m foundry.jobs.worker

echo "started"
