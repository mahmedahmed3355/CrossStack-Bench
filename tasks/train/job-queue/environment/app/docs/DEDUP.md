# Idempotent enqueue

A job may carry an idempotency `key`. Two enqueues with the same key in the same queue must make **one** job,
so a producer that retries after a timeout does not run its work twice.

## The key index

```
<DATA_DIR>/keys.db   SQLite: keys(queue, key, id, enqueued_at), unique on (queue, key)
```

- A key belongs to its queue. The same key string in two different queues is two different jobs.
- When an enqueue carries a key, the queue looks it up. If the key is present and was stored less than
  `KEY_TTL_MS` ago, no job is made: the enqueue returns the `id` already mapped to that key and counts as
  deduplicated. The payload of the second enqueue is ignored; the first job stands.
- If the key is absent, or its mapping is older than `KEY_TTL_MS`, a new job is made and the mapping is set to
  the new `id` and `enqueued_at`.
- The look-up and the insert are one atomic step. Two equal requests at the same moment make exactly one job:
  one of them stores it, the other finds the key taken and returns that same `id`. The job is written to the
  store only by the request that wins the key.
- An enqueue with no key is never deduplicated.

## Result

`enqueue` prints `{"enqueued": <new jobs>, "ids": [...], "deduplicated": <reused>}`. `ids` has one entry per
input line, in order: a new `id` where a job was made, the existing `id` where the key was reused.

An expired key leaves its old job as it is; only the mapping is replaced. Removing expired mappings is allowed
but not required — an expired mapping must never be honoured, whether or not it is still in the table.
