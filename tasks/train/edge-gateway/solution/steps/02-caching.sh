#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone caching: keys with query and Vary, the storable responses and their lifetime, ETag revalidation, LRU.
set -e

cat > /app/gateway/cache.py <<'PY'
"""The response cache in front of the upstreams."""

import math
import threading
from collections import OrderedDict
from dataclasses import dataclass

from gateway import clock
from gateway.http import Response, cache_control

GATEWAY_HEADERS = ("age", "x-cache")


@dataclass
class Entry:
    response: Response
    stored_at: float
    lifetime: float
    etag: str | None


def lifetime(response: Response):
    """Seconds the response may be kept, or None if it may not be stored."""
    if response.status != 200:
        return None
    directives = cache_control(response.header("cache-control"))
    if {"no-store", "no-cache", "private"} & directives.keys():
        return None
    for name in ("s-maxage", "max-age"):
        value = directives.get(name)
        if value is not None and value.isdigit():
            return int(value)
    return None


def vary_names(response: Response):
    """The lower-case header names of Vary, or None for Vary: *."""
    names = [n.strip().lower() for n in (response.header("vary") or "").split(",") if n.strip()]
    return None if "*" in names else names


def _clean(response: Response) -> Response:
    return Response(response.status, [(k, v) for k, v in response.headers if k.lower() not in GATEWAY_HEADERS],
                    response.body)


class Cache:
    def __init__(self, entries: int = 100):
        self.capacity = entries
        self.entries = OrderedDict()      # (base, vary values) -> Entry, least recently used first
        self.vary = {}                    # base -> header names of the stored response's Vary
        self.lock = threading.Lock()

    def _key(self, base, request):
        names = self.vary.get(base)
        if names is None:
            return None
        return (base, tuple(request.header(n) for n in names))

    def _store(self, base, request, response: Response, now: float) -> None:
        seconds, names = lifetime(response), vary_names(response)
        if seconds is None or names is None:
            return
        with self.lock:
            self.vary[base] = names
            key = (base, tuple(request.header(n) for n in names))
            self.entries[key] = Entry(_clean(response), now, seconds, response.header("etag"))
            self.entries.move_to_end(key)
            while len(self.entries) > self.capacity:
                self.entries.popitem(last=False)

    def serve(self, route: dict, request, fetch):
        """(response, result): the answer to `request`, from the cache or from fetch(request).
        result is "hit", "miss" or "revalidated" for a request that may use the cache, else None."""
        if request.method != "GET" or request.header("authorization") is not None:
            return fetch(request), None
        base = (route["name"], request.path, request.query)
        no_cache = "no-cache" in cache_control(request.header("cache-control"))
        now = clock.now()
        with self.lock:
            key = self._key(base, request)
            entry = self.entries.get(key) if key is not None else None
            if entry is not None:
                self.entries.move_to_end(key)
                age = now - entry.stored_at
                if age < entry.lifetime and not no_cache:
                    return entry.response.with_headers([("Age", str(math.floor(age))), ("X-Cache", "HIT")]), "hit"
        if entry is not None and entry.etag is not None:
            answer = fetch(request.with_headers([("If-None-Match", entry.etag)]))
            if answer.status == 304:
                renewed = lifetime(Response(200, answer.headers))
                with self.lock:
                    entry.stored_at = clock.now()
                    entry.lifetime = renewed if renewed is not None else entry.lifetime
                    entry.etag = answer.header("etag") or entry.etag
                    if key in self.entries:
                        self.entries.move_to_end(key)
                return entry.response.with_headers([("Age", "0"), ("X-Cache", "REVALIDATED")]), "revalidated"
        else:
            answer = fetch(request)
        self._store(base, request, answer, now)
        return _clean(answer).with_headers([("X-Cache", "MISS")]), "miss"
PY
