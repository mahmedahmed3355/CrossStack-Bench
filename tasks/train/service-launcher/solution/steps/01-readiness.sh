#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone readiness: wait for /ready, one copy only, and pid files are not trusted.
set -e

cat > /app/deploy/start.sh <<'EOF'
#!/bin/bash
# Start the service in the background. See docs/SPEC.md.
. "$(dirname "$0")/common.sh"

# supervisor_runs: a pid file proves nothing, so look at the process itself.
supervisor_runs() {
    local pid
    pid=$(cat "$RUN/supervisor.pid" 2>/dev/null)
    alive "$pid" && tr '\0' ' ' < "/proc/$pid/cmdline" | grep -q 'deploy/supervise\.sh'
}

fail() {
    echo "the service did not start: $1, see $LOGS" >&2
    bash deploy/stop.sh > /dev/null
    exit 1
}

# One start.sh at a time. The supervisor must not inherit the lock (9>&-).
exec 9> "$RUN/start.lock"
flock 9

if supervisor_runs; then
    message="already running"
else
    message="started"
    rm -f "$RUN/stop" "$RUN/supervisor.pid" "$RUN/service.pid"
    setsid nohup bash deploy/supervise.sh > /dev/null 2>&1 < /dev/null 9>&- &
    supervisor=$!
fi

deadline=$(($(date +%s%N) / 1000000 + START_TIMEOUT * 1000))
until curl -fs -o /dev/null --max-time 2 "http://127.0.0.1:$SERVICE_PORT/ready"; do
    if [ -n "${supervisor:-}" ] && ! alive "$supervisor"; then
        fail "the supervisor ended"
    fi
    if [ $(($(date +%s%N) / 1000000)) -ge "$deadline" ]; then
        fail "not ready after $START_TIMEOUT seconds"
    fi
    sleep 0.1
done
echo "$message"
EOF
