You are taking over the data platform in `/app`: a log, consumers, a daily export, an HTTP API and its
telemetry. It handles payments, and its numbers cannot be trusted. Make it match the documents in `docs/`,
starting with `docs/OVERVIEW.md`. They are the reference for everything, also for the parts that were never
written.

What we know, by area:

1. **Log.** Records with the same key end up in different partitions, two writers at once destroy a partition, and
   after a crash the log cannot be read any more. Half of the commands do not exist.
2. **Replica.** It differs from the source database: old values come back, deleted rows return, and some amounts and
   times are off. One bad event stops it for good.
3. **Windows.** Totals are wrong after every restart, results are published several times, and the same log gives
   different answers.
4. **Export.** Payments around midnight are in the wrong file or in two, people downloading a day get broken files,
   and every run rewrites everything.
5. **API.** Pages skip and repeat payments, balances do not add up, and clients that retry create events twice.
   Bad requests get a 500.
6. **Telemetry.** Nobody can work with the metrics and logs: a series for every payment id, no ids to follow a request, and
   card numbers in clear text. The alert evaluation is a first sketch.

You may change anything under /app/ledger, and add files there. Keep the command lines, the HTTP API and the file
formats as documented. Do not change `docs/` or `examples/`.

Everything needed is installed: Python with FastAPI, and SQLite. There is no network. Each area is checked on its own,
so finished areas count even if others are not.
