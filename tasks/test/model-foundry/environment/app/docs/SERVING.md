# Serving

| Request | Response |
| --- | --- |
| `POST /models/{name}/predict` | `{"model": "churn", "version": 4, "scores": [0.13, ...]}` |
| `GET /models/{name}` | `{"name", "version", "production", "error"}` |

## Predictions

- The body is `{"rows": [{"tenure_months": 12, ...}, ...]}` with 1 to 256 rows. A row maps the name of every
  feature of the model to a number. The order of the names has no meaning.
- A row with a missing or an unknown feature is a 422 for the whole request.
- `scores[i]` belongs to `rows[i]`: the sigmoid of the model output for the standardized row.
- `version` is the version that computed **all** scores of the response.
- A model that does not exist, or has no production version, is a 404.

## Micro-batching

- Requests that arrive while the first one waits (`BATCH_WINDOW_MS`) share a forward pass.
- A forward pass never has more than `MAX_BATCH_ROWS` rows. Larger requests are split.
- Requests for different models or versions never share a forward pass.
- Batching is invisible: every request gets the scores it would get alone.
- A failing forward pass fails the requests in it with a 500, and nothing else. Later requests work.

## Hot reload

- When another version becomes production, the API serves it within `RELOAD_SECONDS` plus one second, without
  a restart. No request fails because of the change.
- The API checks `model.pt` against the `sha256` of its manifest before using it.
- If the production version is corrupt or cannot be loaded, the API keeps serving the version it has. If it
  has none, predictions are a 503. When the problem is gone, it is noticed like a new version.
- `GET /models/{name}`: `version` is the version being served (`null` if there is none), `production` the
  version the registry wants, and `error` a text if that one cannot be used, `null` otherwise. A model that
  does not exist, or has no production version, is a 404. The answer is as fresh as the predictions.
