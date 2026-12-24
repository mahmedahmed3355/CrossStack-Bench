# Telemetry

## Metrics

`GET /metrics` returns the Prometheus text format (`Content-Type: text/plain; version=0.0.4; charset=utf-8`). Every metric has one
`# HELP` and one `# TYPE` line before its samples, label values are escaped as the format demands (`\\`, `\"` and `\n`), and the last
line ends with a newline.

| Metric | Type | Labels |
| --- | --- | --- |
| `http_requests_total` | counter | `method`, `route`, `status` |
| `http_request_duration_seconds` | histogram | `method`, `route` |
| `log_end_offset` | gauge | `topic`, `partition` |
| `replica_lag` | gauge | `partition` |
| `replica_dead_letters` | gauge | |

- Every finished request counts, also one that failed with an exception (status 500). `/metrics` and `/healthz` count too.
- `route` is the pattern of the route (`/payments/{payment_id}`), never the path, so the number of series stays small. A request that
  matches no route has the route `unmatched`. A method other than GET, HEAD, POST, PUT, PATCH, DELETE and OPTIONS is `other`.
- The buckets of the histogram are 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10 and `+Inf`. As usual in this format, a bucket
  counts everything up to its limit, and there are `_sum` and `_count`.
- `log_end_offset` is there for every partition of every topic. `replica_lag` is the number of records of the topic `changes` that
  still exist and that the replica has not read (from its `offsets` table; without one, nothing was read).
  `replica_dead_letters` is the number of rows in its `dead_letters`, 0 without a replica.

## Request logs

The service writes one JSON object per line to stdout, for every finished request except those to `/metrics` and `/healthz`:

```json
{"ts": "2026-03-01T08:00:00.250Z", "level": "info", "event": "request", "request_id": "...", "trace_id": "...", "span_id": "...",
 "method": "GET", "route": "/payments", "path": "/payments", "query": {"limit": "5"}, "status": 200, "duration_ms": 3.2}
```

- `level` is `error` for a status of 500 or more, `warning` from 400 on, and `info` otherwise.
- `query` maps every name to its value; with several values for a name, the last one counts.
- A request that failed with an exception also has `error` (`"ValueError: text"`) and `stack` (the traceback). The client gets a 500 with
  `{"detail": "internal error", "request_id": "..."}` and nothing about the exception.
- Whatever is in a request, a log entry stays one line.

Code of the service logs with `logging.getLogger("ledger")`, for example `logger.info("batch stored", extra={"fields": {"rows": 5}})`.
This gives a line with `ts`, `level`, `event` (the message) and the fields. Inside a request it also has the `request_id`, `trace_id` and
`span_id` of that request, in sync and in async routes, also when many requests run at the same time. With `exc_info`, `error` and
`stack` are added.

**Nothing secret.** The value of a query parameter named `token`, `password`, `secret`, `api_key` or `card` (in any case) is replaced by
`[redacted]`. So is every card number in any text of a log line: 13 to 19 digits that pass the Luhn check, with nothing between them, or
with single spaces or dashes. A longer run of digits is not a card number, and neither is one that fails the check.
The only exception are `request_id`, `trace_id` and `span_id`: they are always written unchanged, because a random id can look like a
card number too, and a line must be found by the id in the response.

## Request ids and traces

- `X-Request-Id` of the request is used when it has 1 to 64 letters, digits, `.`, `_` or `-`. Otherwise the service makes a new id.
- `traceparent` is the W3C header `00-<trace id>-<parent id>-<flags>` with 32, 16 and 2 lowercase hexadecimal digits. The trace continues with
  that trace id and a new span id. An invalid header (another format, another version, or an id with zeros only) starts a new trace.
- Every response has the headers `X-Request-Id` and `traceparent` (with the span id of the log line; the flags are those that came in, or
  `01`), also a 404, a 422 and a 500.

## Alerts

`python -m ledger.alerts --rules rules.json --samples samples.jsonl [--every 15]` replays recorded samples and prints every change of an
alert as a JSON line. Examples are in `examples/`.

A sample is `{"time", "metric", "labels", "value"}`, with the time in whole seconds. Samples are in the order of time. A series is a metric
with one set of labels.

A rule has `name`, `metric`, `labels` (optional: only series that have these labels), `kind`, `window` (seconds), `op` (`>`, `>=`, `<`, `<=`),
`threshold`, `for` (seconds, default 0) and `keep_firing_for` (seconds, default 0).

Rules are evaluated at the time of the first sample and then every `--every` seconds, up to and including the last moment that is not after the
last sample. At a time `t` only samples in the window count: `t - window < time <= t`.

| `kind` | Value | One alert per |
| --- | --- | --- |
| `value` | the newest sample in the window | series |
| `rate` | increase per second between the first and the last sample in the window. When a sample is lower than the one before, the counter was reset and started again at 0. Needs two samples with different times | series |
| `absent` | no value (`null`); the condition is true when the rule has no sample in the window. No `op` and `threshold` | rule, with the `labels` of the rule |

For `value` and `rate`, the condition is true when `value op threshold`; without a value it is false.

- When the condition becomes true, the alert is **pending**. When it has been true at every evaluation for at least `for` seconds, it is
  **firing**; with `for` 0 it is firing at once, without being pending first.
- When the condition becomes false while the alert is pending, the alert is gone, and nothing is printed.
- When it becomes false while the alert is firing, the alert is **resolved** as soon as the condition has been false for at least
  `keep_firing_for` seconds, counted from the first evaluation at which it was false. If it is true again before that, the alert just goes on.

Output, ordered by time, then alert name, then labels (as JSON with sorted keys):

```json
{"time": 1200, "alert": "HighLag", "labels": {"partition": "2"}, "state": "firing", "value": 812.0}
```

`state` is `pending`, `firing` or `resolved`. `value` is the value at that evaluation, `null` if there is none.
