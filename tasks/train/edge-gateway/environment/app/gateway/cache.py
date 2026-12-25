"""The response cache in front of the upstreams."""

import math
import threading
from collections import OrderedDict

from gateway import clock
from gateway.http import cache_control


class Cache:
    def __init__(self, entries: int = 100):
        self.capacity = entries
        self.entries = OrderedDict()      # key -> (response, stored_at, ttl)
        self.lock = threading.Lock()

    def serve(self, route: dict, request, fetch):
        """(response, result): the answer to `request`, from the cache or from fetch(request).
        result is "hit", "miss" or "revalidated" for a request that may use the cache, else None."""
        if request.method != "GET" or request.header("authorization") is not None:
            return fetch(request), None
        key = (route["name"], request.path)
        now = clock.now()
        with self.lock:
            entry = self.entries.get(key)
        if entry is not None:
            response, stored_at, ttl = entry
            age = now - stored_at
            if age <= ttl:
                return response.with_headers([("Age", str(math.floor(age))), ("X-Cache", "HIT")]), "hit"
        response = fetch(request)
        directives = cache_control(response.header("cache-control"))
        if response.status == 200 and "max-age" in directives:
            with self.lock:
                self.entries[key] = (response, now, float(directives["max-age"]))
                while len(self.entries) > self.capacity:
                    self.entries.popitem(last=False)
        return response.with_headers([("X-Cache", "MISS")]), "miss"
