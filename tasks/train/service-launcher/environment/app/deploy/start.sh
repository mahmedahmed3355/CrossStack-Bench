#!/bin/bash
# Start the service in the background. See docs/SPEC.md.
. "$(dirname "$0")/common.sh"

if [ -f "$RUN/service.pid" ]; then
    echo "already running"
    exit 0
fi

rm -f "$RUN/stop"
nohup bash deploy/supervise.sh > /dev/null 2>&1 < /dev/null &
echo "started"
