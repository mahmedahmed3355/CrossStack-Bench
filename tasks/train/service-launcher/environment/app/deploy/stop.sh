#!/bin/bash
# Stop the service. See docs/SPEC.md.
. "$(dirname "$0")/common.sh"

touch "$RUN/stop"
kill -9 "$(cat "$RUN/service.pid")"
rm -f "$RUN/service.pid" "$RUN/supervisor.pid"
echo "stopped"
