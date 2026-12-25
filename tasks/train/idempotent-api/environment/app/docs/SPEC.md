# Payments API

Several server processes run at the same time (`uvicorn payments.app:app --port ...`, or with `--workers`). They share the SQLite file `DATABASE` and
nothing else, and each of them can be killed at any time. The bank is at `BANK_URL`.

`payments/app.py` has the routes. Every request has the header `X-Merchant`; a merchant only sees its own payments. A payment looks like this:

    {"id": "5f0c...", "amount": 1250, "currency": "EUR", "description": "order 17", "status": "captured", "created_at": 1767225600}

| Request | |
| --- | --- |
| `POST /payments` | `amount` (cents), `currency`, `description` (optional, `""`). Charges the customer and answers 201 with the payment and the headers `Location` and `ETag`, or 402 if the bank declines |
| `GET /payments` | a page of payments: `limit` (1 to 100), `cursor`, `status` (all optional) |
| `GET /payments/{id}` | one payment with its `ETag` |
| `PATCH /payments/{id}` | changes `description` or `status` |
| `DELETE /payments/{id}` | 204 |

## Idempotency (`payments/idempotency.py`)

Clients do not know if a request that got no answer was done, so they send it again with the same `Idempotency-Key`. **For one key there is never more than one
charge and one payment**, no matter how often, how fast and to which server process the request is sent.

- When a request with a key has got its final answer (201 or 402), every further one gets the same answer: the same status, `Location`, `ETag` and body, byte for byte.
  Also if the payment has been changed or deleted since.
- Requests are the same if their payments are the same. The order of the fields, spaces, and a `description` that is given as `""` or left out make no difference.
  With another payment for a known key the answer is 422, and nothing else happens. That is also so if the first request is not done yet.
- Keys of different merchants have nothing to do with each other.
- A request that arrives while the first one with its key is still running waits for it and gets the same answer.
- If the bank gives no clear answer (`BankError`), our answer is 502. That is not a final answer: with the same key the client can try again at once. The money may have been
  moved already, so all tries for a key use the same `reference` for the bank. It charges a reference only once.
- The same is true if a server process dies in the middle: the request can be sent again to another one and gets a final answer within 10 seconds.
- An invalid payment (422) does not use up its key.
- While one request waits for a slow bank, requests with other keys and all reads go on.

## Pages (`payments/listing.py`)

`{"items": [...], "next_cursor": "..."}`: payments by `created_at`, the newest first, and by `id` (descending) if that is equal. `created_at` has whole seconds, so
that is often the case. `next_cursor` is `null` if there are no more payments, also when the last page is full.

- Payments come and go while a client reads page after page. A payment that is there the whole time appears exactly once. One that is created or
  deleted in the meantime may appear once or not at all. The payment at the end of the last page can be deleted too.
- `limit` can be another one for every page. Every server process accepts the cursors of the others; they have the same `CURSOR_SECRET`.
- A cursor is only good for the list that it comes from: the same merchant and the same `status` (or none).
- Clients must not make or change cursors. Every text that is not exactly a cursor that we gave out for this list gets a 400, even if only one
  character differs.

## Conditional requests (`payments/conditional.py`)

The `ETag` of a payment is a strong one (`"..."`, without `W/`). `GET`, `POST` and `PATCH` give the same one for the same version, and it is another one after every
successful `PATCH`, also if the payment looks like it did some time ago.

- `GET` with `If-None-Match`: 304 without a body, but with the `ETag`, if one of the tags in the list is the current one. `W/"x"` and `"x"` are equal here. `*` always matches.
- `PATCH` and `DELETE` need `If-Match`: without it 428. If none of the tags in the list is the current one 412, and nothing changes. Weak tags (`W/"x"`) never match
  here. `*` matches every version. For a payment that does not exist (any more), or is another merchant's: 404 in all these cases.
- Of several changes with the same `ETag` at the same moment exactly one is done, in all server processes together. The others get 412.

A list of tags is separated by commas, with or without spaces. A tag can contain commas itself.
