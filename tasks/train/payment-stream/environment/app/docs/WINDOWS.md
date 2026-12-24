# Windows

`python -m ledger.windows` reads the topic `payment-events` and computes totals per merchant, currency and window of
`WINDOW_SECONDS`, by the time in the events. With `--once` it stops when it has reached the end of the log. The output
goes to `<DATA_DIR>/windows.db` (SQLite) and to the topic `window-results`.

## Events

The value of a record is `{"id", "merchant", "currency", "amount", "time"}`. `id` and `merchant` are non-empty strings,
`time` is a whole number of milliseconds since 1970, amounts are described in OVERVIEW.md. A record that is anything else
goes to the table `rejected` and has no other effect. Unknown fields are ignored.

## Rules

- A window starts at a multiple of `WINDOW_SECONDS` since 1970. It includes its start and not its end.
- An event counts once. Another event with the same `id` is ignored, however late it comes. (Such events always have the same
  merchant, so they are in the same partition.)
- Every partition has its own clock: the highest `time` of the events read from it so far. (Rejected and repeated
  events do not move it.)
- An event is **late** when `end of its window + ALLOWED_LATENESS_SECONDS <= clock of its partition`, with the clock as it was
  before the event. Late events are not in the totals; they go to the table `late`. All others count.
- A window is **final** when `end + ALLOWED_LATENESS_SECONDS <= clock` for every partition of the topic. A partition without
  events has no clock yet, and no window is final.

So the result depends only on the content of the log: not on how many events are read at a time, in which order partitions
are read, or how often the process was stopped and started. Old segments may be deleted from the log once they were read.

## Output

| Table | Columns |
| --- | --- |
| `windows` | `merchant`, `currency`, `start` (ms), `count`, `total_minor`, `final` (0 or 1) |
| `late` | `id`, `merchant`, `currency`, `amount_minor`, `time` |
| `rejected` | `partition`, `offset`, `reason` |

You may add tables, and columns after these. Readers of the database never see a state in which only a part of the effects
of an event is visible.

When a window becomes final, one record is appended to `window-results`, with the merchant as the key, the end of the
window as the timestamp, and this value:

```json
{"merchant": "Nile Books", "currency": "USD", "start": 1772352000000, "end": 1772352060000, "count": 3, "total": "12.30"}
```

There is **exactly one record for every final window**, whatever happens. The process can die after it appended a record and
before anything about that was saved in `windows.db`: when it starts again, the database is in the state before the append,
but the record is there.

## Running

- Two processes may run at the same time. The result is the same.
- SIGTERM stops the process within 5 seconds, with exit code 0.
