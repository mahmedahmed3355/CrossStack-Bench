"""The service: ingestion, reads and metrics, put together."""

import threading

from views import aggregate, cache, tokens


class Service:
    def __init__(self, capacity: int = 1000, ttl: float = 30.0):
        self.view = aggregate.CustomerTotals()
        self.cache = cache.ReadCache(capacity, ttl)
        self.lock = threading.Lock()
        self.seen_lsn = 0
        self.reads = {"ok": 0, "stale": 0}

    def ingest(self, events: list[dict], through_lsn: int) -> None:
        """Apply one delivered batch; see docs/SPEC.md, Service."""
        self.view.apply_batch(events, through_lsn)
        for event in events:
            if event.get("row"):
                self.cache.invalidate(("totals", event["row"]["customer"]))
        self.seen_lsn = max(self.seen_lsn, through_lsn)

    def read(self, customer: str, min_lsn: int = 0, timeout: float = 1.0) -> dict:
        result = tokens.read(self.view, self.cache, customer, min_lsn, timeout)
        self.reads["ok"] += 1
        return result

    def metrics(self) -> str:
        stats = self.cache.stats()
        lines = [f"views_applied_lsn {self.view.applied_lsn}",
                 f"views_lag {self.seen_lsn - self.view.applied_lsn}",
                 f'views_cache_total{{result="hit"}} {stats["hits"]}',
                 f'views_cache_total{{result="miss"}} {stats["misses"]}',
                 f'views_reads_total{{outcome="ok"}} {self.reads["ok"]}']
        return "\n".join(lines)
