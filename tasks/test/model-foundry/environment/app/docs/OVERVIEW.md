# model-foundry

A small platform that trains churn models, keeps them in a registry and serves predictions. The
documents in this folder are the reference for how it must behave.

| Document | Part | Code |
| --- | --- | --- |
| [TRAINING.md](TRAINING.md) | training runs, checkpoints, resuming | `foundry/training/` |
| [REGISTRY.md](REGISTRY.md) | model versions, promotion, rollback | `foundry/registry.py` |
| [JOBS.md](JOBS.md) | job queue and workers | `foundry/jobs/`, `foundry/api/jobs.py` |
| [SERVING.md](SERVING.md) | predictions, micro-batching, hot reload | `foundry/serving/` |
| [CACHE.md](CACHE.md) | prediction cache | `foundry/serving/cache.py` |
| [DEPLOY.md](DEPLOY.md) | starting, supervising and stopping it all | `deploy/`, `foundry/api/health.py` |

The way from data to predictions: a job is submitted over HTTP, a worker runs the training command,
the result is published as a new version of the model, somebody promotes that version, and the API
starts to serve it.

## Names

Model names match `[a-z0-9][a-z0-9-]*` and have at most 63 characters.

## Settings

Every setting is an environment variable. `foundry/config.py` reads them.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATA_DIR` | `/app/var` | Everything the platform writes: `registry/`, `runs/`, Redis data, pids, logs |
| `REDIS_HOST`, `REDIS_PORT` | `127.0.0.1`, `6379` | Redis |
| `API_PORT` | `8000` | Port of the API |
| `TRAIN_COMMAND` | `python3 -m foundry.training` | Command that workers run for a job |
| `JOB_LEASE_SECONDS` | `15` | How long a job stays with a silent worker |
| `JOB_BACKOFF_SECONDS` | `2` | Wait before the first retry of a job |
| `BATCH_WINDOW_MS` | `10` | How long the first request of a batch waits for others |
| `MAX_BATCH_ROWS` | `64` | Most rows in one forward pass |
| `RELOAD_SECONDS` | `1` | How often the API looks for a new production version |
| `CACHE_ENABLED` | `1` | `0` turns the prediction cache off |
| `PREDICTION_TTL` | `300` | Lifetime of a cached prediction in seconds |

The API is `uvicorn foundry.api.main:app` and a worker is `python3 -m foundry.jobs.worker`, both started
from `/app`. Everything runs on one machine, on the CPU, without root and without network.
