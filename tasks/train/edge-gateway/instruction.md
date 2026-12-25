The HTTP gateway in `/app/gateway` sits in front of our services, and it misbehaves in five ways. Make it match
`docs/SPEC.md`:

1. **Routing.** Requests reach the wrong service, some services see an empty path, our logs lose the client
   chain in `X-Forwarded-For`, internal headers leak through, and a slow service shows up as unreachable.
2. **Caching.** Users get each other's private pages and pages in the wrong language, query strings are
   ignored, the cache keeps the wrong things for the wrong time, and expired pages are fetched again in full
   even when the service could just say they did not change.
3. **Coalescing.** When a popular page expires, every request that arrives at that moment goes to the service.
4. **Rate limits.** One client's traffic blocks everybody else, idle clients build up unlimited credit, and
   `Retry-After` is too short.
5. **Telemetry.** `/metrics` is rejected by Prometheus, misses some requests and loses counts under load.

`app.py`, `http.py`, `upstream.py`, `clock.py` and `docs/` stay as they are. Keep the functions and classes of
the document: the checks use them from other programs, with real upstream servers and many threads.
