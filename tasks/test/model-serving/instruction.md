The classifier service in `/app` has three open tickets. Fix them so it matches `docs/SPEC.md`.

1. The same request to `/predict` gets a different answer every time, and the answers are much
   less accurate than the ones we measured after training.
2. `/predict/batch` returns results that do not match what `/predict` says for the same windows,
   mostly when the windows have different lengths.
3. Clients that send bad data get a 500 instead of a 422, huge requests are accepted and block
   everyone else, and every request reads the model file from disk again.

You may change anything under /app/serving. Do not change the model file or `docs/SPEC.md`.
There are sample requests in `examples/`. The service is started like this, from /app:

    python -m uvicorn serving.main:app --host 0.0.0.0 --port 8000
