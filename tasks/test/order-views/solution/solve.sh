#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
#
# One function per milestone. A test task has no solution/steps/, so no training variants can be
# made from it. Without arguments every milestone is applied, in order; to apply only some of
# them: solve.sh cache tokens
set -e

aggregate() {
cat > /app/views/aggregate.py <<'EOF'
"""The view: order totals per customer, kept up to date change by change."""

import threading


def _active(row) -> bool:
    return row is not None and row["status"] != "cancelled"


class CustomerTotals:
    def __init__(self):
        self.lock = threading.Lock()
        self.orders = {}          # order_id -> (lsn of the last applied change, row or None when deleted)
        self.members = {}         # customer -> {order_id: row} of its active orders
        self.applied_lsn = 0

    def apply_batch(self, events: list[dict], through_lsn: int) -> set:
        """Apply a batch of changes in LSN order; return the customers whose totals may have changed."""
        affected = set()
        with self.lock:
            for event in sorted(events, key=lambda e: e["lsn"]):
                order_id, lsn = event["order_id"], event["lsn"]
                last_lsn, old = self.orders.get(order_id, (None, None))
                if last_lsn is not None and lsn <= last_lsn:
                    continue                            # a duplicate, or older than what is applied
                new = event["row"] if event["op"] == "upsert" else None
                if old is not None:
                    self.members.get(old["customer"], {}).pop(order_id, None)
                    affected.add(old["customer"])
                if new is not None:
                    if _active(new):
                        self.members.setdefault(new["customer"], {})[order_id] = new
                    affected.add(new["customer"])
                self.orders[order_id] = (lsn, new)      # a delete is remembered with its LSN
            self.applied_lsn = max(self.applied_lsn, through_lsn)
        return affected

    def get(self, customer: str) -> dict:
        with self.lock:
            rows = list(self.members.get(customer, {}).values())
        return {"orders": len(rows), "amount_cents": sum(r["amount_cents"] for r in rows),
                "last_order_ms": max((r["created_ms"] for r in rows), default=None)}
EOF
}

cache() {
cat > /app/views/cache.py <<'EOF'
"""A read cache in front of the view."""

import threading
from collections import OrderedDict

from views import clock


class ReadCache:
    def __init__(self, capacity: int = 1000, ttl: float = 30.0):
        self.capacity, self.ttl = capacity, ttl
        self.entries = OrderedDict()               # key -> (value, stored_at), least recently used first
        self.generations = {}                      # key -> number of invalidations so far
        self.epoch = 0                             # number of clear() calls so far
        self.lock = threading.Lock()
        self.hits = self.misses = 0

    def get(self, key, load):
        """The cached value for key, or load() (stored for next time unless invalidated meanwhile)."""
        with self.lock:
            entry = self.entries.get(key)
            if entry is not None and clock.now() - entry[1] < self.ttl:
                self.entries.move_to_end(key)
                self.hits += 1
                return entry[0]
            self.misses += 1
            ticket = (self.epoch, self.generations.get(key, 0))
        value = load()
        with self.lock:
            if ticket == (self.epoch, self.generations.get(key, 0)):
                self.entries[key] = (value, clock.now())
                self.entries.move_to_end(key)
                while len(self.entries) > self.capacity:
                    self.entries.popitem(last=False)
        return value

    def invalidate(self, key) -> None:
        with self.lock:
            self.entries.pop(key, None)
            self.generations[key] = self.generations.get(key, 0) + 1

    def clear(self) -> None:
        with self.lock:
            self.entries.clear()
            self.epoch += 1

    def stats(self) -> dict:
        with self.lock:
            return {"hits": self.hits, "misses": self.misses}
EOF
}

tokens() {
cat > /app/views/tokens.py <<'EOF'
"""Reads that can ask to see at least a given LSN (read-your-writes)."""

import time


class StaleRead(Exception):
    """The view did not reach the LSN the reader asked for in time."""


def read(view, cache, customer: str, min_lsn: int = 0, timeout: float = 1.0) -> dict:
    """The customer's totals, from a view that has applied at least min_lsn."""
    deadline = time.monotonic() + timeout
    while view.applied_lsn < min_lsn:
        if time.monotonic() >= deadline:
            raise StaleRead(f"the view is at {view.applied_lsn}, the reader needs {min_lsn}")
        time.sleep(0.002)

    def load():
        lsn = view.applied_lsn                    # first: the totals read next are at least this new
        return {"lsn": lsn, "totals": view.get(customer)}

    key = ("totals", customer)
    entry = cache.get(key, load)
    while entry["lsn"] < min_lsn:                 # cached before the view got there
        cache.invalidate(key)
        entry = cache.get(key, load)
    return {"customer": customer, "lsn": entry["lsn"], **entry["totals"]}
EOF
}

service() {
cat > /app/views/service.py <<'EOF'
"""The service: ingestion, reads and metrics, put together."""

import threading

from views import aggregate, cache, tokens


class Service:
    def __init__(self, capacity: int = 1000, ttl: float = 30.0):
        self.view = aggregate.CustomerTotals()
        self.cache = cache.ReadCache(capacity, ttl)
        self.ingesting = threading.Lock()        # one batch at a time
        self.counting = threading.Lock()
        self.seen_lsn = 0
        self.reads = {"ok": 0, "stale": 0}

    def ingest(self, events: list[dict], through_lsn: int) -> None:
        """Apply one delivered batch; once this returns, every read sees it."""
        with self.ingesting:
            with self.counting:
                self.seen_lsn = max([self.seen_lsn, through_lsn] + [e["lsn"] for e in events])
            for customer in self.view.apply_batch(events, through_lsn):
                self.cache.invalidate(("totals", customer))

    def read(self, customer: str, min_lsn: int = 0, timeout: float = 1.0) -> dict:
        try:
            result = tokens.read(self.view, self.cache, customer, min_lsn, timeout)
        except tokens.StaleRead:
            with self.counting:
                self.reads["stale"] += 1
            raise
        with self.counting:
            self.reads["ok"] += 1
        return result

    def metrics(self) -> str:
        stats = self.cache.stats()
        with self.counting:
            applied, seen, reads = self.view.applied_lsn, self.seen_lsn, dict(self.reads)
        lines = ["# HELP views_applied_lsn LSN the view has applied through.", "# TYPE views_applied_lsn gauge",
                 f"views_applied_lsn {applied}",
                 "# HELP views_lag Changes seen but not applied yet, in LSN.", "# TYPE views_lag gauge",
                 f"views_lag {max(0, seen - applied)}",
                 "# HELP views_cache_total Cache lookups by result.", "# TYPE views_cache_total counter",
                 f'views_cache_total{{result="hit"}} {stats["hits"]}',
                 f'views_cache_total{{result="miss"}} {stats["misses"]}',
                 "# HELP views_reads_total Reads by outcome.", "# TYPE views_reads_total counter",
                 f'views_reads_total{{outcome="ok"}} {reads["ok"]}',
                 f'views_reads_total{{outcome="stale"}} {reads["stale"]}']
        return "".join(line + "\n" for line in lines)
EOF
}

if [ $# -eq 0 ]; then set -- aggregate cache tokens service; fi
for milestone in "$@"; do "$milestone"; done
