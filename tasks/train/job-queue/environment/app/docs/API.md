# The HTTP API

FastAPI, under `taskq/api/`. JSON in and out. A request that is wrong gets a `400`, never a `500`.

## Endpoints

| Method and path | Body | Answer |
| --- | --- | --- |
| `POST /jobs` | `{"queue", "payload", "key"?, "delay_ms"?}` | `201 {"id", "state", "deduplicated": false}`; a reused key gives `200 {"id", "state", "deduplicated": true}` |
| `POST /jobs/claim` | `{"queue", "worker"?}` | `200 {"id", "payload", "attempts", "lease_until", "token"}`, or `204` with no body when nothing is claimable |
| `POST /jobs/{id}/ack` | `{"token"}` | `200 {"ok": true}` / `200 {"ok": false}`; unknown `id` is `404` |
| `POST /jobs/{id}/fail` | `{"token"}` | `200 {"ok": true, "state": "ready"}` / `{"ok": true, "state": "dead"}` / `{"ok": false}`; unknown `id` is `404` |
| `GET /jobs/{id}` | | `200` with the status, or `404` |
| `GET /jobs?queue=&state=&limit=&cursor=` | | `200 {"jobs": [...], "next_cursor"?}` |

The status of a job is `{"id", "queue", "state", "attempts", "enqueued_at", "available_at"}`, read through the
cache (see CACHE.md). `POST /jobs`, claim, ack and fail go through the queue (see QUEUE.md and DEDUP.md).

## Listing

`GET /jobs` returns jobs of a queue, ordered by `id`, newest filters narrowing the set.

- `queue` is required. `state` is optional and must be one of the five states. `limit` is 1..1000, default 100.
- The answer holds up to `limit` jobs and a `next_cursor` when more remain. Passing it as `cursor` returns the
  jobs that follow. A listing never skips a job and never returns one twice, even while jobs are enqueued during
  the paging, because the order is by the `id`, which never changes.
- A cursor is opaque and signed with `CURSOR_SECRET`. A cursor that was changed, or made with another secret or
  for another `queue`/`state` filter, is a `400`. `limit` and `state` must match the cursor's.

## Errors

A body that is not JSON, a missing or wrong field, an unknown `state`, a `limit` out of range, a bad cursor —
each is a `400` with `{"error": "<reason>"}`. A retried `POST /jobs` that carries the same `key` returns the
same `id` instead of making a second job, so a client that retries after a timeout enqueues once.
