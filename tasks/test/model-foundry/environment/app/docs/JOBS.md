# Jobs

Training jobs are submitted to the API, kept in Redis and run by any number of workers. How they are
stored in Redis is up to the implementation.

## API

| Request | Response |
| --- | --- |
| `POST /jobs` | 202 and the job |
| `GET /jobs/{id}` | 200 and the job, or 404 |
| `GET /jobs?state=queued&limit=50` | `{"jobs": [...]}`, newest first; both parameters are optional |
| `POST /jobs/{id}/cancel` | 202 and the job, 404, or 409 if it is already finished |

The body of `POST /jobs` is `{"name", "config", "priority", "max_attempts"}`. `name` is a model name (see
OVERVIEW.md) and `config` any JSON object. `priority` is 0 to 9 (default 0) and `max_attempts` 1 to 10
(default 3). `limit` is 1 to 500 and counts the jobs that are returned. Anything else is a 422.

A job looks like this:

```json
{"id": "...", "name": "churn", "state": "succeeded", "priority": 0, "attempts": 1, "max_attempts": 3,
 "error": null, "result": {"val_loss": 0.41}, "version": 4}
```

`state` is `queued`, `running`, `succeeded`, `failed` or `cancelled`. The last three are final: a finished
job never changes again. A job that waits for a retry is `queued`.

**Idempotency.** With an `Idempotency-Key` header, repeating a request creates no second job: the answer is
200 with the job of the first request. The same key with a different body is a 409. This also holds for
requests that arrive at the same moment.

## Running a job

- Workers take the job with the highest priority first, and the oldest one among equals. A free worker
  starts a waiting job within a second.
- Every start of a job counts as one attempt. A job never runs twice at the same time.
- The worker writes `config` to `<DATA_DIR>/runs/<id>/config.json` and runs `TRAIN_COMMAND` with
  `--config <that file> --out <DATA_DIR>/runs/<id>`. If the job was started before, it adds `--resume`.
- Exit code 0: the worker publishes `model.pt` with `metrics.json` from the run directory to the registry
  under the name of the job. The job is `succeeded`, `result` is the content of `metrics.json` and `version`
  the published version.
- Exit code 64: the config is unusable. The job is `failed` at once.
- Any other exit code: the job is retried until it had `max_attempts` attempts, then it is `failed`. The
  wait before the retry is `JOB_BACKOFF_SECONDS`, and doubles with every further retry. Other jobs run in
  the meantime.
- `error` of a failed job holds the last 20 lines the command wrote to stderr.

## When things go wrong

- **A worker dies** (`kill -9`) or freezes: when nothing was heard from it for `JOB_LEASE_SECONDS`, the job
  goes back to the queue, and another worker starts it within two more seconds. That is a new attempt. If
  there are no attempts left, the job is `failed`, with an `error` that says so.
- **A long job** keeps its worker as long as that worker is alive, also when it runs much longer than the
  lease.
- **A frozen worker that comes back** after its job was given away has lost the job. It stops its command and
  changes nothing: neither the job nor the registry.
- **SIGTERM** to a worker: it stops its command, gives the job back to the queue right away and exits within
  5 seconds with code 0. This start does not count as an attempt. An idle worker just exits.
- **Cancel**: a queued job is `cancelled` at once. For a running job the worker stops the command; within
  5 seconds the job is `cancelled` and no process of the command is left.
- **Redis is away** for a moment: workers keep running and carry on when it is back.

A command may start processes of its own. Stopping a command means stopping all of them.
