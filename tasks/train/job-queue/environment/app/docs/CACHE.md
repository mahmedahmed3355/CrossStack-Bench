# The status cache

`GET /jobs/{id}` is read far more often than a job changes, so its answer is cached. The cache must never
hand back a status the job has already left, and must never hold one for ever.

## Behaviour

The cache maps a job `id` to a snapshot of its status and the time it was cached (`cached_at`).

- **Read.** On `GET /jobs/{id}` the cache is used when it holds the `id` and `now - cached_at < CACHE_TTL_MS`.
  Otherwise it is a miss: the current state is read from the store, put in the cache with `cached_at = now`,
  and returned. An entry with `now - cached_at >= CACHE_TTL_MS` is a miss and is not served.
- **Write.** Every change the API makes to a job — an enqueue, a claim, an ack, a fail — updates the cache for
  that `id` in the same step, by replacing its entry with the new status or by dropping it. A read that follows
  a change in the same process sees the change at once, never the status from before it (read-your-writes).
- A `GET` for an `id` the store does not know is a miss that is not cached, and answers `404`.

The cache is the API process's own. It bounds how stale a status can be for changes made elsewhere (another
process claiming or failing a job) to `CACHE_TTL_MS`; for changes the API itself makes there is no staleness at
all, because those invalidate the entry.

Nothing about the cache changes what the store holds: it is only a faster path to the same answer. Turning the
cache off (every read a miss) must give the same statuses, only slower.
