# payment-stream

A small data platform for payments. Changes of a source database and payment events arrive in an
append-only log. Consumers turn them into a replica and into totals per minute, a batch job exports
the replica by day, an HTTP API serves it, and telemetry shows how all of it is doing.

```
source database ──> log topic "changes" ─────────> replicate ──> replica.db ──> export, API
clients ──> API ──> log topic "payment-events" ──> windows ────> windows.db, topic "window-results"
```

The documents in this folder are the reference for how it must behave.

| Document | Part | Code |
| --- | --- | --- |
| [LOG.md](LOG.md) | the log on disk | `ledger/log.py` |
| [REPLICA.md](REPLICA.md) | applying changes | `ledger/replicate.py` |
| [WINDOWS.md](WINDOWS.md) | totals by event time | `ledger/windows.py` |
| [EXPORT.md](EXPORT.md) | daily files | `ledger/export.py` |
| [API.md](API.md) | the HTTP API | `ledger/api/` |
| [TELEMETRY.md](TELEMETRY.md) | metrics, logs, traces, alerts | `ledger/telemetry/`, `ledger/alerts.py` |

## Money

Amounts travel as decimal strings and are stored as whole numbers of the smallest unit ("minor units").
How many decimals a currency has is in `ledger/money.py`: `"12.30"` USD is 1230, `"500"` JPY is 500, and
`"1.250"` KWD is 1250. Amounts are exact, always.

- An amount that is read is a string with an optional minus sign, digits, and at most as many decimals as the
  currency has (`"5"`, `"5.1"` and `"5.10"` are the same USD amount). Anything else is invalid, and so is a
  currency that is not in the table.
- An amount that is written always has exactly as many decimals as the currency: `"5.10"`, `"-0.05"`, `"500"`.

## Settings

Every setting is an environment variable. `ledger/config.py` reads them.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATA_DIR` | `/app/var` | Everything the platform writes |
| `PARTITIONS` | `4` | Partitions of a new topic |
| `SEGMENT_BYTES` | `1048576` | Size at which the log starts a new segment |
| `WINDOW_SECONDS` | `60` | Length of a window |
| `ALLOWED_LATENESS_SECONDS` | `30` | How long a window waits for late events |
| `EXPORT_TIMEZONE` | `Africa/Cairo` | Time zone that decides where a day begins |
| `EXPORT_ROWS_PER_FILE` | `10000` | Most rows in one export file |
| `CURSOR_SECRET` | `local-secret` | Key that protects page cursors |
| `RATE_PER_SECOND` | `0` | Requests per second and client for `POST /events`; `0` means no limit |
| `RATE_BURST` | `20` | Requests a client can make at once |

Processes can be killed at any moment (`kill -9`) and are started again with the same command. Nothing that
was finished may be lost or done twice because of that.
