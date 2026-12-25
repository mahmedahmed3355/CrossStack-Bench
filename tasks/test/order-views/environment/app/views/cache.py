"""A read cache in front of the view."""

import threading
from collections import OrderedDict

from views import clock


class ReadCache:
    def __init__(self, capacity: int = 1000, ttl: float = 30.0):
        self.capacity, self.ttl = capacity, ttl
        self.entries = OrderedDict()               # key -> (value, stored_at)
        self.lock = threading.Lock()
        self.hits = self.misses = 0

    def get(self, key, load):
        """The cached value for key, or load() (stored for next time)."""
        with self.lock:
            entry = self.entries.get(key)
            if entry is not None and clock.now() - entry[1] <= self.ttl:
                self.hits += 1
                return entry[0]
            self.misses += 1
        value = load()
        with self.lock:
            self.entries[key] = (value, clock.now())
            while len(self.entries) > self.capacity:
                self.entries.popitem(last=False)
        return value

    def invalidate(self, key) -> None:
        with self.lock:
            self.entries.pop(key, None)

    def clear(self) -> None:
        with self.lock:
            self.entries.clear()

    def stats(self) -> dict:
        return {"hits": self.hits, "misses": self.misses}
