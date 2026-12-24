# Prediction cache

Scores are cached in Redis, one entry per row.

- Key: `pred:<name>:<version>:<digest>`. The digest is the SHA-256 (hex) of the row as a JSON list of floats
  in the order of the features of the model, without spaces: `[12.0,55.5,0.0]`. So the same row has the same
  key whatever the order of its names, and whether a value was sent as `12` or `12.0`.
- Value: the score as a JSON number. A cached score is exactly the score that was computed.
- Entries expire after `PREDICTION_TTL` seconds.
- Only rows that are not in the cache go through the model. A request with 10 rows, 9 of them cached,
  computes one.
- The version is part of the key, so a promotion never serves scores of the old version.
- The response header `X-Cache-Hits` is the number of rows of the request that came from Redis.
- **Identical rows are computed once**, also when they are in one request or in requests that arrive at the
  same time.
- `CACHE_ENABLED=0` turns all of this off; `X-Cache-Hits` is then `0`.

The cache must never make things worse:

- When Redis is down or does not answer (it can also hang, with its port open), predictions still work and
  every single one takes less than 2 seconds. Many requests in a row must not all wait for a timeout: 50 of
  them take less than 10 seconds.
- An entry that is not a JSON number is treated like a missing one.
- The cache is used again within 5 seconds after Redis is back.
