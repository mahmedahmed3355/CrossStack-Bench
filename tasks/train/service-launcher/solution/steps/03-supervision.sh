#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone supervision: restart with backoff, give up in a crash loop, respect run/stop.
set -e

cat > /app/deploy/supervise.sh <<'EOF'
#!/bin/bash
# Run the service and keep it running. Started by start.sh. See docs/SPEC.md.
. "$(dirname "$0")/common.sh"

service=""
sleeper=""
failures=()

# On SIGTERM: do not start the service again, and ask it to stop.
on_term() {
    touch "$RUN/stop"
    [ -n "$service" ] && kill -TERM "$service" 2>/dev/null
    [ -n "$sleeper" ] && kill "$sleeper" 2>/dev/null
}

finish() {
    rm -f "$RUN/service.pid" "$RUN/supervisor.pid"
    exit "$1"
}

trap on_term TERM
echo $$ > "$RUN/supervisor.pid"

while [ ! -e "$RUN/stop" ]; do
    setsid python3 /app/service/server.py >> "$LOGS/service.log" 2>&1 &
    service=$!
    echo "$service" > "$RUN/service.pid"
    log "service started, pid $service"

    # A signal also ends `wait`, so ask again until the service is really gone.
    code=0
    while alive "$service"; do
        wait "$service"
        code=$?
    done
    [ -e "$RUN/stop" ] && break
    log "service ended with code $code"
    kill -KILL -- "-$service" 2>/dev/null
    service=""
    rm -f "$RUN/service.pid"

    now=$(date +%s)
    recent=("$now")
    for time in "${failures[@]}"; do
        [ $((now - time)) -lt "$FAILURE_WINDOW" ] && recent+=("$time")
    done
    failures=("${recent[@]}")
    count=${#failures[@]}
    if [ "$count" -ge "$MAX_FAILURES" ]; then
        log "giving up: $count failures in $FAILURE_WINDOW seconds, the last one with code $code"
        finish 1
    fi

    delay=$((BACKOFF_MS * (1 << (count - 1))))
    log "restart in $delay ms"
    sleep "$((delay / 1000)).$(printf '%03d' $((delay % 1000)))" &
    sleeper=$!
    wait "$sleeper"
    sleeper=""
done

log "stopped"
finish 0
EOF
