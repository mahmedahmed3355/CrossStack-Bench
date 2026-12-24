#!/bin/bash
# Run the service and keep it running. Started by start.sh. See docs/SPEC.md.
. "$(dirname "$0")/common.sh"

echo $$ > "$RUN/supervisor.pid"
setsid python3 /app/service/server.py >> "$LOGS/service.log" 2>&1 &
service=$!
echo "$service" > "$RUN/service.pid"
log "service started, pid $service"

wait "$service"
log "service ended with code $?"
