# The replica

`python -m ledger.replicate` reads the topic `changes` and keeps copies of two tables of the source database in
`<DATA_DIR>/replica.db` (SQLite). With `--once` it stops when it has reached the end of the log. Without, it
goes on; a new event is in the replica within 2 seconds.

## Events

The value of a record is a JSON object:

```json
{"table": "payments", "op": "u", "lsn": 1207, "before": {"id": "p1"},
 "after": {"id": "p1", "account_id": "a7", "merchant": "Nile Books", "currency": "KWD",
           "amount": "1.250", "status": "settled", "created_at": "2026-03-01T10:00:00.250+02:00"}}
```

- `op` is `c` (create), `u` (update) or `d` (delete). `lsn` is the position of the change in the source database, a
  whole number. Different changes have different numbers.
- Events of `c` and `u` have all columns of the row in `after`, those of `d` have at least the `id` in `before`.
- A value `"__unchanged__"` means that the source did not send the column because this change did not touch it. It
  only occurs in `name` and `country` of accounts and `merchant` of payments.
- An update can change the `id` of a row: `before` has the old one, `after` the new one. (Without `before`, or
  without an `id` in it, the `id` did not change.) Such an event has no `"__unchanged__"` values.
- `created_at` is an ISO 8601 time with an offset from UTC. The replica stores milliseconds since 1970.

## What the replica must be

Events can arrive more than once and in any order, even events of the same row. **Once all events were read, the
tables are the same as if every change had been applied exactly once, in the order of `lsn`.** For example:

- an older update that arrives after a newer one changes nothing, except in a column that the newer one marked as
  `"__unchanged__"`;
- an update that arrives after the delete it came before does not bring the row back; one with a higher `lsn` does;
- a column of a row has no value (`NULL`) if no event since the last delete had one.

## Tables

| Table | Columns |
| --- | --- |
| `accounts` | `id`, `name`, `country`, `status` |
| `payments` | `id`, `account_id`, `merchant`, `currency`, `amount_minor`, `status`, `created_at` |
| `offsets` | `topic`, `partition`, `next_offset` |
| `dead_letters` | `topic`, `partition`, `offset`, `reason`, `value` |
| `stats` | `name`, `value` |

You may add tables, and columns after these.

- `offsets` always fits the other tables: every event before `next_offset` is in them, none after it is. This holds
  at any moment for everybody who reads the database, and after every crash.
- `stats` has a row `events_read`: the number of records read, each counted once.
- Two processes may run at the same time. The result is the same.

## Invalid events

A record that cannot be applied goes to `dead_letters`, with a text in `reason` and the unchanged bytes in `value`, and
the next one follows. That is: no JSON object, an unknown `table` or `op`, an `lsn` that is not a whole number, a
missing `id` (an `id` is a non-empty string), a missing column, a column that is not a string, an invalid amount or
currency (see OVERVIEW.md) or an invalid `created_at`. Unknown columns and unknown fields are ignored.

## Stopping

SIGTERM stops the process within 5 seconds, with exit code 0.
