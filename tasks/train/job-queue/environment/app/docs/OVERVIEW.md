# job-queue

A durable job queue. Producers enqueue jobs over an HTTP API; workers claim them, do the work, and
acknowledge them. A crash-safe store on disk holds every job, a cache serves hot status reads, and a
worker runtime processes jobs and shuts down without losing any.

```
producers ──> API POST /jobs ─────────> store (append-only) ──> ready jobs
workers ───> API claim / worker loop ──> lease ──> ack / fail ──> store
status  ───> API GET /jobs/{id} ───────> cache ──> store
```

The documents in this folder are the reference for how it must behave.

| Document | Part | Code |
| --- | --- | --- |
| [STORE.md](STORE.md) | the job store on disk | `taskq/store.py` |
| [QUEUE.md](QUEUE.md) | claim, lease and retry | `taskq/queue.py` |
| [DEDUP.md](DEDUP.md) | idempotent enqueue | `taskq/keys.py` |
| [CACHE.md](CACHE.md) | the status cache | `taskq/cache.py` |
| [LIFECYCLE.md](LIFECYCLE.md) | the worker and shutdown | `taskq/worker.py` |
| [API.md](API.md) | the HTTP API | `taskq/api/` |

## Jobs

A job is work to be done once. It has these fields.

| Field | Meaning |
| --- | --- |
| `id` | 26-character ULID, assigned when the job is stored, unique and sortable by time |
| `queue` | the queue it belongs to, a non-empty string of `[a-z0-9-]` |
| `payload` | an arbitrary UTF-8 string, at most 65535 bytes |
| `key` | an optional idempotency key, a string of at most 255 bytes (see DEDUP.md) |
| `state` | one of `ready`, `leased`, `done`, `failed`, `dead` |
| `attempts` | how many times the job has been claimed |
| `enqueued_at` | milliseconds since 1970, when the job was first stored |
| `available_at` | milliseconds; the job cannot be claimed before this time |
| `lease_until` | milliseconds; set while `leased`, else absent |

A job moves `ready → leased` on a claim, `leased → done` on an ack, `leased → ready` when its lease expires
or it is failed with attempts left, and `leased → dead` when it is failed with no attempts left. `done` and
`dead` are final.

## Time

All times are integer milliseconds since 1970 in UTC. The code reads the clock through `taskq.clock.now_ms()`
so a test can control it; nothing calls `time.time()` directly.

## Settings

Every setting is an environment variable. `taskq/config.py` reads them.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATA_DIR` | `/app/var` | Everything the queue writes |
| `SEGMENT_BYTES` | `1048576` | Size at which the store starts a new segment |
| `LEASE_MS` | `30000` | How long a claim holds a job before its lease expires |
| `MAX_ATTEMPTS` | `5` | Claims a job gets before a failure sends it to `dead` |
| `RETRY_BACKOFF_MS` | `1000` | Base delay before a failed job may be claimed again |
| `KEY_TTL_MS` | `86400000` | How long an idempotency key is remembered |
| `CACHE_TTL_MS` | `5000` | How long a status may be served from the cache |
| `DRAIN_MS` | `25000` | How long shutdown waits for in-flight jobs |
| `CURSOR_SECRET` | `local-secret` | Key that protects page cursors |

Processes can be killed at any moment (`kill -9`) and are started again with the same command. Nothing that
was finished may be lost or done twice because of that. "Done twice" means acknowledged twice: a job may be
*delivered* more than once (a crashed worker's job comes back), but at most one ack ever takes effect.
