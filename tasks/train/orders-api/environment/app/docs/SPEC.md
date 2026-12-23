# orders-api specification

This document is the reference for how the service must behave.

## API

| Request | Response |
| --- | --- |
| `GET /orders` | `{"orders": [<id>, ...]}` |
| `GET /orders/{id}?currency=USD` | `{"id": <int>, "currency": "USD", "total": "12.34"}` |
| `PUT /orders/{id}` | Replaces `items` and `coupon`, returns the updated order |
| `GET /healthz` | See "Health" |

- `currency` is optional, defaults to `USD` and is case-insensitive.
- `total` is a string with exactly two decimals.
- An unknown order returns 404. An unsupported currency returns 400.
- Orders are loaded at startup from the JSON file named by `ORDERS_DATA`. Updates are kept
  in memory; the service never writes to that file.

An order looks like this. Prices and coupon values are decimal strings in USD, and a unit
price may have more than two decimals.

```json
{
  "id": 1,
  "customer": "Example Ltd",
  "items": [{"sku": "BOLT-M4", "quantity": 10, "unit_price": "0.125"}],
  "coupon": {"type": "percent", "value": "10"}
}
```

## Order total

Computed in this order, with exact decimal arithmetic:

1. **Subtotal**: the sum of `quantity * unit_price` over all items.
2. **Coupon**: subtracted from the subtotal.
   - `percent`: `value` percent of the subtotal.
   - `fixed`: `value` USD, but never more than the subtotal.
   - `null` or missing: no discount.
3. **Tax**: 14% of the discounted subtotal, computed once for the whole order.
4. **Currency**: discounted subtotal plus tax, multiplied by the fixed rate below.
5. **Rounding**: the result is rounded once, here, to two decimals. Halves round up
   (`0.125` becomes `0.13`). Nothing is rounded before this step.

| Currency | Units per 1 USD |
| --- | --- |
| USD | 1 |
| EUR | 0.92 |
| GBP | 0.79 |
| EGP | 48.50 |

## Cache

Computed totals are cached in Redis at `REDIS_HOST`:`REDIS_PORT`.

- Key: `order:{id}:{currency}`, with the currency in upper case, for example `order:1:EUR`.
- Value: the total, exactly as returned by the API, for example `12.34`.
- Every key expires after 300 seconds.
- While a key exists, `GET /orders/{id}` serves the total from it.
- Updating an order removes its cached totals in all currencies, so the next read returns
  the new total.
- `CACHE_ENABLED=0` turns the cache off: totals are computed on every request and Redis is
  not needed.
- If Redis goes down while the service is running, totals are computed without the cache.

## Health

`GET /healthz` checks Redis on every call.

- Redis answers a ping: status 200.
- Redis does not answer: status 503, within 5 seconds of Redis going down.
- When Redis comes back, the endpoint returns 200 again without a service restart.

## Launch

`bash deploy/start.sh` starts everything on a machine where nothing is running yet.

- All settings come from `deploy/service.env`: `APP_PORT` is the port of the service, and
  `REDIS_PORT` is the port of Redis, for both the server and the service.
- Redis and the service run in the background as the current user. No root is needed.
- With the cache enabled, the service exits at startup if it cannot reach Redis. Redis can
  take several seconds to get ready on a busy host, so the script waits (up to 10 seconds)
  until Redis answers a ping, and only then starts the service.
- `/healthz` returns 200 within 20 seconds of running the script.
- The script does not supervise Redis: if Redis stops later, nothing restarts it
  automatically.
