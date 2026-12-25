`/app/views` keeps live order totals per customer for our dashboards: it applies order changes from a stream that
delivers them at least once and out of order, and answers reads from many threads through a cache. Customers
complain that their totals are wrong, that an order they just placed does not show up even when the page asks
for it, and that some totals never update again. Make it match `docs/SPEC.md`:

- **aggregate**: the totals after late, repeated and deleted changes, orders that move to another customer,
  cancelled orders.
- **cache**: freshness, eviction, counts under load, and a value loaded before a change must not be stored
  after the change invalidated it.
- **tokens**: a read that asks for an LSN waits for it, and never gets an older value from the cache.
- **service**: ingestion, invalidation, read counts and `metrics()`.

`clock.py` and `docs/` stay as they are. Keep the classes and functions of the document: the checks use them
from other programs, with many threads.
