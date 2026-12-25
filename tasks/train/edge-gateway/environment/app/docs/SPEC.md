# gateway: specification

`gateway.app.Gateway(routes, cache_entries=100).handle(request)` answers one HTTP request
(`gateway.http.Request`) with a `gateway.http.Response`; `python -m gateway.serve routes.json PORT` puts it
behind an HTTP server. `app.py`, `http.py`, `upstream.py` and `clock.py` are fixed: the parts below are in
`proxy.py`, `cache.py`, `flight.py`, `ratelimit.py` and `telemetry.py`, and they may be used from many threads
at once. Time always comes from `clock.now()`, called through the module (`from gateway import clock`).

A route is a dict: `name`, `prefix`, `upstream` (`http://host:port`), and optionally `strip_prefix` (default
false), `timeout` (seconds, default 10) and `rate_limit` (`{"capacity", "refill_per_second"}`). A prefix is
`/` or starts with `/` and does not end with `/`. Header names compare in any case; header lists keep their
order unless something below says otherwise.

## Routing (`proxy.py`)

- `match(routes, path)`: the route with the **longest** prefix that matches, or `None`. A prefix matches when
  the path equals it or continues it with `/` (`/api` matches `/api` and `/api/x`, not `/apis`); `/` matches
  every path.
- `target(route, path, query)`: the path sent upstream, followed by `?query` when the query is not empty. With
  `strip_prefix`, the prefix is removed from the path, and an empty result becomes `/` (a `/` prefix leaves the
  path as it is).
- Hop-by-hop headers are `Connection`, `Keep-Alive`, `Proxy-Authenticate`, `Proxy-Authorization`, `TE`,
  `Trailer`, `Transfer-Encoding`, `Upgrade`, and every header whose name is listed in a `Connection` header
  (comma-separated). They are never passed on, in either direction.
- `request_headers(headers, client_ip, upstream_host)`: the client's headers without the hop-by-hop ones,
  `Host`, `X-Forwarded-For` and `X-Forwarded-Host`, followed by `Host: <upstream_host>`,
  `X-Forwarded-For: <every X-Forwarded-For value the client sent, in order, then client_ip, joined with ", ">`
  and, if the client sent a `Host`, `X-Forwarded-Host: <that host>`.
- `response_headers(headers)`: the upstream's headers without the hop-by-hop ones.
- `forward(route, request)`: sends the request with `upstream.fetch` (the route's timeout) and returns the
  upstream's status, `response_headers` and body, whatever the status. If the upstream does not answer in time
  (`UpstreamTimeout`) the answer is a `504`, and if it cannot be reached (any other `UpstreamError`) a `502`,
  both `json_response(code, {"error": ...})`.

## Caching (`cache.py`)

`Cache(entries).serve(route, request, fetch)` returns `(response, result)`, where `fetch(request)` sends a
request upstream (through coalescing). Only `GET` requests without an `Authorization` header use the cache;
for any other request `serve` returns `(fetch(request), None)`.

- **Storing.** A response is stored when its status is `200` and its `Cache-Control` has `s-maxage=N` or
  `max-age=N` (N an integer `>= 0`; `s-maxage` wins when both are there) and none of `no-store`, `no-cache`,
  `private`. N is its lifetime in seconds. A `Vary: *` response is not stored.
- **Keys.** An entry belongs to the route's `name`, the request's path and query string exactly, and the
  values the request had for the headers named in the stored response's `Vary` (absent counts as a value of its
  own). A later request uses an entry only if all of that is the same.
- **Fresh.** An entry stored at time `t` with lifetime N is fresh while `now - t < N`. A fresh entry answers
  with the stored response plus `Age: <floor(now - t)>` and `X-Cache: HIT` (result `hit`), unless the request
  has `Cache-Control: no-cache`.
- **Revalidation.** When the entry is not fresh (or the request has `no-cache`) and the stored response had an
  `ETag`, the request is sent with `If-None-Match: <that ETag>`. A `304` answer makes the entry fresh again
  from now (with the `304`'s lifetime when it gives one, else the old lifetime, and its `ETag` if it has one) and
  answers with the stored response plus `Age: 0` and `X-Cache: REVALIDATED` (result `revalidated`). Any other
  answer is treated like a normal fetch.
- **Fetch.** Otherwise the request goes upstream; its answer is stored if it may be, and returned with
  `X-Cache: MISS` (result `miss`). A storable answer replaces the old entry for the key.
- **Size.** At most `entries` responses are kept; storing one more evicts the least recently **used** (stored
  or served from the cache).
- `Age` and `X-Cache` from the upstream are always replaced by the gateway's own.

## Coalescing (`flight.py`)

`SingleFlight().run(route, request, fn)` returns `fn()`. Identical `GET` and `HEAD` requests that are in flight
at the same time share one call of `fn`: the first one calls it, the others wait for its result (or its
exception, which is raised in every one of them). Requests are identical when the route, method, path, query
string and headers are the same (header names in any case, values exactly, order does not matter). Once the
call is over, the next request calls `fn` again: nothing is remembered. Other methods are never shared, and
requests that are not identical never wait for each other.

## Rate limits (`ratelimit.py`)

`RateLimiter().check(route, request)` returns `(allowed, headers)`. Routes without `rate_limit` always give
`(True, [])`. Otherwise every client of the route has a token bucket: the client is the `X-Api-Key` header,
or the `client_ip` without one. A bucket starts full (`capacity` tokens) and gains `refill_per_second` tokens
per second, continuously, up to `capacity`. A request takes one token when there is at least one: allowed, with
`RateLimit-Remaining: <floor(tokens left)>`. Otherwise it is refused with
`Retry-After: <ceil((1 - tokens) / refill_per_second)>`, or no `Retry-After` when `refill_per_second` is 0.
No request may take a token that another one already took.

## Telemetry (`telemetry.py`)

`Telemetry` counts what `app.py` tells it: `request(route_name or None, status)`, `cache(route_name, result)`,
`upstream(route_name)`. `render()` returns the `/metrics` page (Prometheus text format, every line ending in
`\n`; `/metrics` itself is not counted):

```
# HELP gateway_requests_total Requests answered, by route and status code.
# TYPE gateway_requests_total counter
gateway_requests_total{route="<name>",code="<status>"} <n>
# HELP gateway_cache_total Cache lookups, by route and result.
# TYPE gateway_cache_total counter
gateway_cache_total{route="<name>",result="<hit|miss|revalidated>"} <n>
# HELP gateway_upstream_requests_total Requests sent upstream, by route.
# TYPE gateway_upstream_requests_total counter
gateway_upstream_requests_total{route="<name>"} <n>
```

A request without a route counts as `route="none"`. Only combinations seen at least once have a line. Lines are
sorted by route name; then by status code as a number, or by result in the order `hit`, `miss`, `revalidated`.
No count may be lost when many threads report at once.
