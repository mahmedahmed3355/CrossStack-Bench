You are taking over the job queue in `/app`: a durable store, a claim/lease delivery layer, idempotent
enqueue, a status cache, a worker runtime and an HTTP API. Jobs are being lost, run twice, and reported
wrong. Make it match the documents in `docs/`, starting with `docs/OVERVIEW.md`. They are the reference for
everything, also for the parts that were never written.

What we know, by area:

1. **Store.** Jobs written just before a crash are gone after a restart, and the remains of a half-written
   job stop the store from opening at all. Recovery rebuilds a wrong state, and half of the commands do not
   exist.
2. **Queue.** Two workers claim the same job, a worker that dies keeps its job forever, and `ack` succeeds on
   a lease that already expired. Jobs that fail are retried forever instead of going to the dead-letter queue.
3. **Dedup.** The same idempotency key makes a second job, and two equal requests at the same moment both get
   through. A key is honoured even after it should have expired.
4. **Cache.** `GET /jobs/{id}` returns a state the job already left: after an `ack` or a claim the cached
   status is stale, and a value is served long past its lifetime.
5. **Lifecycle.** On shutdown the worker drops the job in its hand, health says ready before recovery is done,
   and a worker restarted after `kill -9` runs jobs a second time.
6. **API.** Pages skip and repeat jobs, a client that retries an enqueue creates duplicates, and bad requests
   get a 500 instead of a 400.

You may change anything under `/app/taskq`, and add files there. Keep the command lines, the HTTP API and the
on-disk formats as documented. Do not change `docs/` or `examples/`.

Everything needed is installed: Python with FastAPI, and SQLite. There is no network. Each area is checked on
its own, so finished areas count even if others are not.
