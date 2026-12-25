# The queue

Claiming, leases and retries, on top of the store. Every change is an event in the store, so the queue
is crash-safe for free: a claim is a `lease` event, an ack is an `ack` event, a failure is a `fail` event.

## Claiming

A job is **claimable** in its queue when `available_at <= now` and it is either `ready`, or `leased` with
`lease_until <= now` (its lease has expired). Among the claimable jobs of a queue the next one is the one
with the smallest `available_at`, and among equal `available_at` the smallest `id`.

`claim` takes that job and leases it:

- `attempts` becomes one more than before.
- `lease_until` becomes `now + LEASE_MS`.
- it writes one `lease` event and returns the job together with a **token**, the decimal string of the new
  `attempts`.
- Two claims at the same moment never return the same job. A claim is atomic: it reads the claimable set and
  writes its `lease` without another claim slipping in between.
- When nothing is claimable it returns no job.

A `leased` job whose `lease_until` has passed is claimable again on its own, with no event written: a worker
that dies holding a job does not keep it. The job is **delivered** again; this is why work must be idempotent.

## Finishing a job

`ack` and `fail` carry the job `id` and a token. They take effect only when the job is `leased`, the token
equals the job's current `attempts`, and `now < lease_until`. A token from an earlier claim (a job since
re-leased), or a lease that has expired, is refused and changes nothing.

- `ack` makes the job `done`.
- `fail` returns the job to the queue: if `attempts >= MAX_ATTEMPTS` the job becomes `dead`, otherwise it
  becomes `ready` with `available_at = now + RETRY_BACKOFF_MS * 2**(attempts - 1)`.

Because a job is claimed at most `MAX_ATTEMPTS` times, a job that keeps failing ends in `dead`, never looping
for ever. `done` and `dead` are final: a claim never touches them.

## Command line

`python -m taskq.queue <command>`

| Command | Result |
| --- | --- |
| `enqueue` | Reads JSON lines `{"queue", "payload", "key"?, "delay_ms"?}` from stdin, enqueues each, prints `{"enqueued": <number>, "ids": [...]}` |
| `claim --queue Q [--worker W]` | Claims one job and prints `{"id", "payload", "attempts", "lease_until", "token"}`, or `{"id": null}` when nothing is claimable |
| `ack --id ID --token T` | Prints `{"ok": true}` or `{"ok": false}` |
| `fail --id ID --token T` | Prints `{"ok": true, "state": "ready"}` / `{"ok": true, "state": "dead"}`, or `{"ok": false}` |

- `enqueue` assigns each job a fresh `id` (a ULID) and sets `enqueued_at` and `available_at` to `now`, plus
  `delay_ms` if given. An idempotency `key` is handled as in DEDUP.md.
- Exit codes: 0 done, 2 wrong usage or invalid input.
