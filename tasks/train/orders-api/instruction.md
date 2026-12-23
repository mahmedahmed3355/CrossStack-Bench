Orders service (`/app`) has three open tickets. Fix them so the service matches `docs/SPEC.md`.

1. Some order totals are off by a cent or two, and orders with a coupon are wrong.
2. After an order is updated, the API keeps returning the old total. The same order
   requested in two currencies can return the same number.
3. The service reports healthy while Redis is down, and `deploy/start.sh` sometimes
   does not start the service at all.

You may change anything under /app/orders and /app/deploy. Do not change docs/SPEC.md
or data/orders.json. When you are done, `bash deploy/start.sh` must start Redis and the
service on the port in deploy/service.env.
