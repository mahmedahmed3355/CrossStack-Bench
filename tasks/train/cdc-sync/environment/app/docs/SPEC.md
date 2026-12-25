# cdc: specification

`python -m cdc sync --source DIR --db FILE [--batch N]` follows a stream of row changes (`cdc/stream.py`) and
applies them to a SQLite replica (`cdc/store.py`). The stream delivers every change **at least once**: an
event can come twice, and it can come late, after newer changes to the same key. The replica must end up the
same as if every change had been applied exactly once, in LSN order, however the events arrive and however
often the process is killed and restarted. `store.py`, `stream.py` and `__main__.py` are fixed; the parts
below are in `apply.py`, `tombstones.py` and `sync.py`. The database is only ever opened with `store.connect`.

## Events

```json
{"lsn": 1042, "table": "users", "op": "insert" | "update" | "delete", "key": "user-7", "row": {...}}
```

`lsn` is the position of the change in the source database's log: every change has its own, and a higher LSN
is a later change. Inserts and updates carry the whole new row (`row`); deletes carry no row.

## Applying (`apply.py`)

`apply_events(conn, events)` applies one batch inside the caller's transaction (it never commits) and returns
`{"inserted": n, "updated": n, "deleted": n, "skipped": n}`:

- The batch is applied in LSN order (events with the same LSN keep their order in the batch).
- An event is **applied** when its LSN is greater than `tombstones.latest_lsn(conn, key)` (or that is
  `None`); otherwise it is **skipped** (a duplicate or a late change). Each event counts once, in `skipped`
  or in the count of its `op`.
- An applied insert or update stores its row with its LSN (`store.put_row`), whether or not the key has a
  row; an applied delete calls `tombstones.delete(conn, key, lsn)`.

## Deletes (`tombstones.py`)

- `delete(conn, key, lsn)` removes the key's row and remembers the delete in `tombstones` with its LSN, so
  that a late insert or update of that key with a lower LSN cannot bring the row back. A later change with a
  higher LSN can.
- `latest_lsn(conn, key)` is the highest LSN applied to the key: of its row or of its tombstone, whichever is
  higher; `None` when it has neither.
- `compact(conn, watermark)` forgets the tombstones with an LSN **below** `watermark` (the caller knows that no
  change older than the watermark can still arrive) and returns how many it forgot. Other tombstones stay.

## Following the stream (`sync.py`)

`run(source, db_path, batch_size)` applies everything in the stream that is not applied yet and returns how
many events it read:

- **Batches.** The events not applied yet, in stream order, are cut into batches of `batch_size` consecutive
  events (the last one may be smaller). Each batch goes to `apply_events` once, and its counts are added to
  the `stats` table (`store.add_stat`).
- **Exactly once.** The rows, the tombstones and the `stats` of a batch, and the record of how far the stream
  has been applied, change together or not at all: the process may be killed at any moment (also between two
  statements, or right after a commit), and the next `run` continues so that every event of the stream has
  been through `apply_events` exactly once in the end. In particular, `stats` never counts an event twice.
- **Following.** A later `run` reads only what is new: new lines at the end of a segment, and new segments. A
  run with nothing new changes nothing.
