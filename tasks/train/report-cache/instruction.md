The sales reports in `/app` are slow, so somebody put a Redis cache in front of them (`reports/`). Since then there are
three open tickets. Fix them so the library matches `docs/SPEC.md`.

1. Some people get the report of somebody else, for example with the wrong currency. At the same time, requests for the same
   report often miss the cache, and Redis only ever grows.
2. Every morning, when everybody opens the same report, the servers are at 100% for a minute: they all compute it at once.
3. After sales are corrected with `update_sales`, other servers keep showing the old numbers, and so does the report for all
   regions.

You may change anything under /app/reports except `compute.py` and `config.py`. Do not change `docs/` or `data/`.

There is no Redis running yet: `redis-server --daemonize yes` starts one. `python -m reports north --currency EUR` prints a
report.
