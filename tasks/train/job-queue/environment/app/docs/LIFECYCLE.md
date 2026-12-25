# The worker and shutdown

A worker claims jobs, does their work, and acks them. It must be safe to kill at any moment and to stop on
purpose, without losing a job or doing one twice.

## The loop

`python -m taskq.worker run --queue Q [--max N] [--poll-ms MS]` claims a job, does its work, acks it, and goes
again. With `--max N` it exits after N jobs are done (for tests); without it, it runs until asked to stop. When
nothing is claimable it waits `--poll-ms` (default 100) and tries again.

The work of a job is to record it once: append one line `{"id", "payload"}` to `<DATA_DIR>/done.log` and
`fsync`. Because a job may be delivered more than once, the work is **idempotent by `id`**: a job whose `id` is
already in `done.log` is acked without being appended again. So `done.log` holds each job `id` at most once,
however often the job is delivered or the worker restarts.

## Shutdown

On `SIGTERM` the worker shuts down gracefully:

- it stops claiming new jobs;
- it finishes the job in its hand — the work and the ack — if that fits within `DRAIN_MS`;
- then it exits 0.

A job still running when `DRAIN_MS` passes is left as it is: `leased`, not acked. Its lease expires and it is
delivered again later. A graceful shutdown never drops a job half-done and never acks a job whose work it did
not finish.

## Health and recovery

A running worker keeps `<DATA_DIR>/health.json`: `{"ready", "draining"}`.

- At startup the worker first recovers — it loads the store's state — and only then sets `ready` true. Health
  is **not** ready while that recovery is still going.
- On `SIGTERM` it sets `draining` true and `ready` false at once, before the drain finishes.
- On exit the file is removed.

`python -m taskq.worker health` prints the file's content, or `{"ready": false, "draining": false}` when there
is none. A worker started again after `kill -9` recovers from the store and does not re-run a job whose `id` is
already in `done.log`.
