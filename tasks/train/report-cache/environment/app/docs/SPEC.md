# Report cache

`reports.cache.get_report(region, currency="USD", group_by="product", filters=None)` returns a sales report.
`reports.sales.update_sales(region, sales)` changes the sales. Many threads and many processes use both at the same
time, with one Redis on `127.0.0.1:$REDIS_PORT` (default 6379) that other programs use too.

`reports.compute.build_report` does the work and is slow (up to 5 seconds). It is correct, and it is the only place where
reports are computed. With `CACHE_ENABLED=0` every call goes straight to it, and Redis is not needed. With the cache, the
result must always be the same as without.

## Keys

- Two requests share a cache entry exactly when they ask for the same report: the same region, currency, grouping and
  filters.
- `filters` maps a field to the list of values that are allowed. The order of the fields, the order of the values, and values
  that are listed twice have no meaning. No filters is the same as `None`. Values can contain any characters.
- The keys of reports start with `report:`. Each of them expires, between 60 and 300 seconds after it was written.

## One computation at a time

- When many callers ask for a report that is not in the cache, one of them computes it. The others wait and get the same
  result. This holds across threads and processes.
- Different reports do not wait for each other.
- If the process that computes a report dies, the others go on: one of them starts to compute it at most 10 seconds later.
- If computing fails, the caller gets the exception, and the next request for the report tries again without any delay.

## Changed sales

- When `update_sales` has returned, every caller in every process gets reports with the new sales. This also holds for a report
  that was being computed while the sales changed.
- The region `all` adds up all regions, so a change in any region changes it.
- Reports of other regions stay in the cache. So does everything else in Redis.
