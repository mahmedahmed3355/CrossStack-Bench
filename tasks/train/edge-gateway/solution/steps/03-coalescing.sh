#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone coalescing: one call per set of identical GET/HEAD requests in flight, results and errors shared, nothing kept.
set -e

cat > /app/gateway/flight.py <<'PY'
"""Request coalescing: identical requests that arrive together share one upstream call."""

import threading


class _Call:
    def __init__(self):
        self.done = threading.Event()
        self.result = None
        self.error = None


def identity(route: dict, request) -> tuple:
    headers = tuple(sorted((k.lower(), v) for k, v in request.headers))
    return (route["name"], request.method, request.path, request.query, headers)


class SingleFlight:
    def __init__(self):
        self.lock = threading.Lock()
        self.calls = {}

    def run(self, route: dict, request, fn):
        """fn() for this request, shared with identical requests that are in flight at the same time."""
        if request.method not in ("GET", "HEAD"):
            return fn()
        key = identity(route, request)
        with self.lock:
            call = self.calls.get(key)
            leader = call is None
            if leader:
                call = self.calls[key] = _Call()
        if not leader:
            call.done.wait()
            if call.error is not None:
                raise call.error
            return call.result
        try:
            call.result = fn()
            return call.result
        except BaseException as exc:
            call.error = exc
            raise
        finally:
            with self.lock:
                del self.calls[key]
            call.done.set()
PY
