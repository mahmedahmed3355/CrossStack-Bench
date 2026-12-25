# The store

An append-only log of job events on disk, folded into the current state of every job. Many processes
append and read at the same time. It knows nothing about claiming or leases (see QUEUE.md); it only
records what happened and survives a crash.

## Files

```
<DATA_DIR>/store/<first position>.seg   first position with 20 digits
```

A segment holds records one after another. All numbers are unsigned and big-endian.

| Field | Bytes | |
| --- | --- | --- |
| length | 4 | number of bytes after the CRC |
| crc | 4 | CRC-32 (`zlib.crc32`) of the body |
| body | length | one event, UTF-8 JSON |

An event is a JSON object with a `type` and an `id`, and the fields that type carries.

| `type` | Carries | Means |
| --- | --- | --- |
| `put` | `queue`, `payload`, `key?`, `enqueued_at`, `available_at` | a new job, `state` `ready`, `attempts` 0 |
| `lease` | `attempts`, `lease_until` | the job is `leased` now, with this attempt count |
| `ack` | | the job is `done` |
| `fail` | `state` (`ready` or `dead`), `available_at` | the job left the lease |

You may add other files next to the segments, but readers and writers must work on a store that has only them.

## Rules

- The current state of a job is its `put` with every later event for the same `id` applied in the order the
  events are on disk. The newest event wins. `state`, `attempts`, `lease_until` and `available_at` follow the
  events; `lease_until` is absent except right after a `lease`.
- Records have a position that starts at 0 and has no gaps. A new segment starts when the current one is not
  empty and the record would make it larger than `SEGMENT_BYTES`.
- Any number of processes may append at the same time, also to a store that does not exist yet. When `append`
  returns, the record is on disk (`fsync`), and a new segment's directory entry is on disk too.
- A process can die in the middle of an append. What it leaves is an incomplete record at the end of the newest
  segment: the file ends too early, or the last record has a wrong CRC. Readers treat it as not there. The next
  append removes it and takes its position.
- Any other damage is an error: a wrong CRC that is followed by more data, or a damaged record in an older
  segment. It is never skipped silently.

## Command line

`python -m taskq.store <command>`

| Command | Result |
| --- | --- |
| `append` | Reads JSON event lines from stdin, appends each, prints `{"appended": <number>}` |
| `state [--id ID] [--queue Q] [--state S]` | One JSON line per job of the current state, sorted by `id`; the filters narrow it |
| `verify` | `{"ok": true, "records": <number>}`, or `{"ok": false, "errors": [{"segment", "position"}]}` with the byte position of the first damaged record of every damaged segment |

- `append` writes each event in the order it is read. At the first line that is not a valid event it stops with
  exit code 2; the lines before it are in the store.
- Exit codes: 0 done, 2 wrong usage or invalid input, 5 damaged (`state` prints the jobs it could read before
  the damage first; also for `verify`).
