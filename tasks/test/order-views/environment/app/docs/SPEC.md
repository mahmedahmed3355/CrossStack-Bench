# views: specification

`views.service.Service` keeps live order totals per customer from a stream of order changes and answers
reads from many threads, through a cache, with read-your-writes guarantees. Everything below may be called
from many threads at once. The parts are `aggregate.py`, `cache.py`, `tokens.py` and `service.py`;
`clock.py` is fixed (the cache's only clock: call `clock.now()` through the module).

## Changes

```json
{"lsn": 512, "op": "upsert", "order_id": "o-17",
 "row": {"customer": "c-3", "amount_cents": 1999, "status": "open", "created_ms": 1767225600000}}
{"lsn": 530, "op": "delete", "order_id": "o-17"}
```

Every change has its own LSN; a higher LSN is a later change. An upsert carries the whole new row of the
order (its customer may differ from before). Changes are delivered **at least once and not in order**, in
batches: `apply_batch(events, through_lsn)` / `ingest(events, through_lsn)` also says that every change with
an LSN up to `through_lsn` has now been delivered (changes above it may come early).

## The view (`aggregate.py`)

`CustomerTotals()`:

- `apply_batch(events, through_lsn)` applies the batch in LSN order. A change to an order is applied only if
  its LSN is higher than the last change applied to that order (a delete included: a late upsert must not
  bring a deleted order back). It returns the set of customers whose totals may have changed: the customer of
  the order's row before and after every applied change. `applied_lsn` becomes `through_lsn` if that is
  higher; it never goes down.
- `get(customer)` returns `{"orders": n, "amount_cents": n, "last_order_ms": n or None}` over the customer's
  **active** orders (status not `cancelled`): how many, their amounts added up, and the highest `created_ms`
  (`None` without active orders). After any sequence of batches it equals the totals computed from scratch
  from the latest applied change of every order.
- `applied_lsn` is an attribute (an int).

## The cache (`cache.py`)

`ReadCache(capacity, ttl)`:

- `get(key, load)` returns the stored value while it is fresh: `clock.now() - stored_at < ttl`, where
  `stored_at` is when it was stored. Otherwise it calls `load()`, stores the result (with the time it is
  stored) and returns it. Concurrent misses for the same key may each call `load()`.
- `invalidate(key)` drops the key's entry **and** every value for that key whose `load()` was in progress when
  `invalidate` was called must not be stored (it is still returned to its own caller). `clear()` does the same
  for every key. A value that was loaded before a change and stored after its invalidation would be served
  forever.
- At most `capacity` entries; storing one more evicts the least recently **used** (stored or returned from
  the cache).
- `stats()` returns `{"hits": n, "misses": n}`: every `get` counts exactly once, also under load.

## Read-your-writes (`tokens.py`)

`read(view, cache, customer, min_lsn=0, timeout=1.0)` returns
`{"customer": ..., "lsn": L, "orders": ..., "amount_cents": ..., "last_order_ms": ...}`, where the totals are
those of the view at an applied LSN of at least `L`, and `L >= min_lsn`:

- If `view.applied_lsn < min_lsn`, it waits (polling is fine) until the view gets there; after `timeout`
  seconds of waiting it raises `StaleRead`.
- It reads through `cache.get(("totals", customer), load)`, where `load` records `view.applied_lsn` **before**
  it reads `view.get(customer)` (so the LSN it records is never newer than the totals).
- A cached entry with an LSN below `min_lsn` is not good enough: the key is invalidated and loaded again.

## Service (`service.py`)

`Service(capacity=1000, ttl=30.0)` builds its parts through the modules, `aggregate.CustomerTotals()` and
`cache.ReadCache(capacity, ttl)`, and reads with `tokens.read`.

- `ingest(events, through_lsn)`: one batch at a time (concurrent calls are applied one after the other).
  It applies the batch to the view and invalidates `("totals", c)` for every customer `c` that
  `apply_batch` returned, so that once `ingest` returns, every read sees the batch. It keeps the highest LSN
  seen in any event or `through_lsn` (`seen_lsn`).
- `read(customer, min_lsn=0, timeout=1.0)`: `tokens.read` on the service's view and cache; counts each read as
  `ok` or `stale` (a `StaleRead`, which it raises again).
- `metrics()` returns (Prometheus text format, every line ending in `\n`):

```
# HELP views_applied_lsn LSN the view has applied through.
# TYPE views_applied_lsn gauge
views_applied_lsn <int>
# HELP views_lag Changes seen but not applied yet, in LSN.
# TYPE views_lag gauge
views_lag <seen_lsn - applied_lsn, never below 0>
# HELP views_cache_total Cache lookups by result.
# TYPE views_cache_total counter
views_cache_total{result="hit"} <int>
views_cache_total{result="miss"} <int>
# HELP views_reads_total Reads by outcome.
# TYPE views_reads_total counter
views_reads_total{outcome="ok"} <int>
views_reads_total{outcome="stale"} <int>
```
