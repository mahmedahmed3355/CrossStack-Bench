#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone ratelimit: a capped token bucket per client, Retry-After rounded up, under a lock.
set -e

cat > /app/gateway/ratelimit.py <<'PY'
"""Rate limits per route and client."""

import math
import threading

from gateway import clock


class RateLimiter:
    def __init__(self):
        self.buckets = {}               # (route name, client) -> (tokens, time of the last update)
        self.lock = threading.Lock()

    def check(self, route: dict, request) -> tuple[bool, list]:
        """(allowed, headers to add to the response)."""
        limit = route.get("rate_limit")
        if not limit:
            return True, []
        capacity, rate = limit["capacity"], limit["refill_per_second"]
        key = (route["name"], request.header("x-api-key") or request.client_ip)
        with self.lock:
            now = clock.now()
            tokens, last = self.buckets.get(key, (capacity, now))
            tokens = min(capacity, tokens + (now - last) * rate)
            allowed = tokens >= 1
            if allowed:
                tokens -= 1
            self.buckets[key] = (tokens, now)
        if allowed:
            return True, [("RateLimit-Remaining", str(math.floor(tokens)))]
        return False, ([("Retry-After", str(math.ceil((1 - tokens) / rate)))] if rate > 0 else [])
PY
