#!/bin/bash
# Stops the API server that cluster/up.sh started.
if [ -f /tmp/cluster/pids ]; then
    kill $(cat /tmp/cluster/pids) 2> /dev/null
    rm -f /tmp/cluster/pids
    sleep 1
fi
