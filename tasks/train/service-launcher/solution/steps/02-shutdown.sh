#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone shutdown: SIGTERM first, SIGKILL for what is left, and nothing stays behind.
set -e

cat > /app/deploy/stop.sh <<'EOF'
#!/bin/bash
# Stop the service. See docs/SPEC.md.
. "$(dirname "$0")/common.sh"

# pid_of FILE SCRIPT: the pid in FILE, if that process really runs SCRIPT
pid_of() {
    local pid
    pid=$(cat "$RUN/$1" 2>/dev/null)
    if alive "$pid" && tr '\0' ' ' < "/proc/$pid/cmdline" | grep -q "$2"; then
        echo "$pid"
    fi
}

# group_alive PGID: whether any process of the group is left
group_alive() {
    ps -eo pgid=,stat= | awk -v group="$1" '$1 == group && $2 !~ /^Z/ { found = 1 } END { exit !found }'
}

touch "$RUN/stop"
supervisor=$(pid_of supervisor.pid 'deploy/supervise\.sh')
[ -n "$supervisor" ] && kill -TERM "$supervisor" 2>/dev/null

groups=""
deadline=$(($(date +%s%N) / 1000000 + STOP_TIMEOUT * 1000))
while true; do
    # The supervisor may have started the service a moment ago, so look again every time.
    service=$(pid_of service.pid 'service/server\.py')
    if [ -n "$service" ] && [[ " $groups " != *" $service "* ]]; then
        groups="$groups $service"
        kill -TERM "$service" 2>/dev/null
    fi

    left=""
    for group in $groups; do
        group_alive "$group" && left="$left $group"
    done
    if [ -z "$left" ] && ! alive "$supervisor"; then
        break
    fi
    if [ $(($(date +%s%N) / 1000000)) -ge "$deadline" ]; then
        for group in $left; do
            kill -KILL -- "-$group" 2>/dev/null
        done
        [ -z "$left" ] && kill -KILL "$supervisor" 2>/dev/null
    fi
    sleep 0.1
done

rm -f "$RUN/service.pid" "$RUN/supervisor.pid"
echo "stopped"
EOF
