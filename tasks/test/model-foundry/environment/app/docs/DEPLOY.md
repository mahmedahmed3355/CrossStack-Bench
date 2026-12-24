# Deployment

`bash deploy/start.sh` starts Redis, the API and the workers in the background. `bash deploy/stop.sh` stops
them. Both work from any directory.

## Settings

`deploy/foundry.env` holds the defaults. A variable that is already set in the environment wins over the
file. Besides the settings in OVERVIEW.md there are:

| Variable | Default | Meaning |
| --- | --- | --- |
| `WORKERS` | `2` | Number of workers |
| `START_TIMEOUT` | `30` | Seconds until `start.sh` gives up |

## Processes

- The processes are `redis`, `api`, and `worker-1` to `worker-<WORKERS>`. `<DATA_DIR>/run/<process>.pid` holds
  the pid of the process itself, `<DATA_DIR>/logs/<process>.log` its output. You may add other processes, for
  example a supervisor, and other files.
- A process that dies, for whatever reason, is started again within 5 seconds, and its pid file is updated.

## start.sh

- Returns with exit code 0 only when everything runs and `/readyz` answers 200.
- If that does not happen within `START_TIMEOUT` seconds, for example because a port is taken, it stops
  everything it started and exits with another code.
- If the platform is already running, it changes nothing and returns 0.
- Pid files can be stale, after a crash or a reboot. The pid in them may be gone, or belong to a process that
  has nothing to do with the platform. Such files do not prevent a start, and foreign processes are never
  touched.

## stop.sh

- Returns with exit code 0 when all processes are gone, at most 20 seconds later. The API and the workers get a
  SIGTERM and time to finish, Redis goes last. Pid files are removed.
- If nothing is running, it returns 0.
- What is in Redis survives `stop.sh` and `start.sh`: queued jobs are still there.

A process that has exited but was not yet collected by its parent (state `Z`) counts as gone.

## Health

- `GET /healthz`: 200 as long as the API process works, whatever else is broken.
- `GET /readyz`: 200 with `{"status": "ok", "checks": {"redis": "ok", "registry": "ok"}}`. If Redis does not
  answer, or the registry directory cannot be created or written to, the status is 503, `status` is
  `"unavailable"`, and the failed check has another value than `"ok"`. It answers within 3 seconds, also when
  Redis hangs, and recovers by itself.
