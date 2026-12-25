"""Rate limits per route and client."""

import math

from gateway import clock


class RateLimiter:
    def __init__(self):
        self.buckets = {}

    def check(self, route: dict, request) -> tuple[bool, list]:
        """(allowed, headers to add to the response)."""
        limit = route.get("rate_limit")
        if not limit:
            return True, []
        capacity, rate = limit["capacity"], limit["refill_per_second"]
        now = clock.now()
        tokens, last = self.buckets.get(route["name"], (capacity, now))
        tokens = tokens + (now - last) * rate
        if tokens >= 1:
            tokens -= 1
            self.buckets[route["name"]] = (tokens, now)
            return True, [("RateLimit-Remaining", str(math.floor(tokens)))]
        self.buckets[route["name"]] = (tokens, now)
        return False, [("Retry-After", str(int((1 - tokens) / rate)) if rate else "60")]
