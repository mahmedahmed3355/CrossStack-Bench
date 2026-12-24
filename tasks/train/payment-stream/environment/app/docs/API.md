# The API

`uvicorn ledger.api.main:app`, from `/app`. Responses are JSON. Payments and accounts come from `replica.db`; if the file does
not exist (yet) or cannot be read, these routes answer 503 and work again when it is back.

## Payments

`GET /payments/{id}` returns a payment, or 404:

```json
{"id": "p1", "account_id": "a7", "merchant": "Nile Books", "currency": "KWD", "amount": "1.250",
 "status": "settled", "created_at": "2026-03-01T08:00:00.250Z"}
```

The response has a strong `ETag` that changes when the content changes. A request with that tag in `If-None-Match` (which can
also be a list of tags, tags with `W/` in front, or `*`) gets a 304 without a body, and with the `ETag`.

`GET /payments` returns `{"payments": [...], "next_cursor": "..."}`, the newest payments first (by `created_at`, then `id`, both
descending).

| Parameter | |
| --- | --- |
| `account_id`, `status`, `currency` | only payments with this value |
| `from`, `to` | only payments with `from <= created_at < to`; ISO 8601 times with an offset or `Z`, anything else is a 422 |
| `limit` | 1 to 200, default 50 |
| `cursor` | `next_cursor` of the page before |

- `next_cursor` is `null` on the last page, that is, when no payment follows at that moment.
- While somebody walks through the pages, payments come and go. Every payment that is there the whole time appears exactly
  once, and the order never breaks.
- A cursor works only with the filters it was made for; `limit` may change. A cursor with other filters, or one that was not made
  by the service or was altered in any way, is a 400. Cursors stay valid when the service is restarted.

## Accounts

`GET /accounts/{id}/balance` returns the sums of the payments of an account, by status and currency, or 404 if there is no such
account:

```json
{"account_id": "a7", "settled": {"KWD": "1.250", "USD": "-0.05"}, "pending": {}}
```

Only payments with the status `settled` or `pending` count. A currency is listed if there is at least one such payment.

## Events

`POST /events` appends events to the topic `payment-events`, with the merchant as the key:

```json
{"events": [{"id": "e1", "merchant": "Nile Books", "currency": "USD", "amount": "4.10", "time": 1772352001000}]}
```

The answer is a 201 with `{"accepted": 1, "positions": [{"partition": 2, "offset": 17}]}`, one position per event, in order. The value
of a record is the event as a JSON object.

- A request has 1 to 500 events. `id` and `merchant` are strings with 1 to 64 characters, `time` is a whole number that is not
  negative, and the amount must fit the currency (see OVERVIEW.md). Unknown fields are not allowed. If anything is wrong with any
  event, the answer is a 422 and **nothing** is appended.
- A body with more than 1 MiB is a 413, also when its size was not announced.
- **Idempotency.** With an `Idempotency-Key` header, a repeated request appends nothing: the answer is a 200 with the same body as
  the first time. The same key with other events is a 409. This holds for requests that arrive at the same moment and after a
  restart. Only requests that were accepted count: a key of a refused request can be used again.
- **Rate limit.** Every client has a bucket of `RATE_BURST` requests that fills up again with `RATE_PER_SECOND`. A request that finds it
  empty gets a 429 with a `Retry-After` header: whole seconds, rounded up, until a request is possible. The client is the header
  `X-Client-Id`, or the IP address without one. Refused requests take nothing from the bucket. All other requests to this route do.
