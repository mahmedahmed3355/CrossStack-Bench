# Launching the quote service

Three scripts in `deploy/` run the service in `service/`. They work from any directory, as a normal user.

| Script | |
| --- | --- |
| `start.sh` | starts `supervise.sh` in the background and waits until the service is ready |
| `stop.sh` | stops the service and the supervisor |
| `supervise.sh` | runs the service and starts it again when it ends |

How the service itself behaves is described at the top of `service/server.py`.

## Settings

`deploy/launcher.env` is different on every machine. The scripts read it at every start and never assume its values.

| Variable | Meaning |
| --- | --- |
| `SERVICE_PORT`, `WORKERS`, `LOAD_SECONDS` | for the service |
| `START_TIMEOUT` | seconds that `start.sh` waits for the service |
| `STOP_TIMEOUT` | seconds that the service gets to stop by itself |
| `BACKOFF_MS` | milliseconds before the first restart |
| `MAX_FAILURES`, `FAILURE_WINDOW` | the supervisor gives up after this many failures in this many seconds |

All variables of the environment are passed on to the service.

## Files

| File | |
| --- | --- |
| `run/supervisor.pid` | pid of `supervise.sh` |
| `run/service.pid` | pid of the service, which is also the id of its process group (`setsid`) |
| `run/stop` | made by `stop.sh` before anything else, removed by `start.sh`. While it exists, the supervisor never starts the service: when the service has ended, the supervisor exits |
| `logs/supervisor.log`, `logs/service.log` | what the supervisor did, and the output of the service |

You may add other files in `run/`.

## start.sh

- Exits with code 0 only when `GET /ready` on `SERVICE_PORT` answers 200.
- If that does not happen within `START_TIMEOUT` seconds, or the service cannot run at all, it stops the service with `stop.sh`,
  says what is wrong on stderr, and exits with another code.
- There is never more than one supervisor and one service. If they are running, `start.sh` starts nothing, waits until the
  service is ready, and exits with 0. This also holds when `start.sh` is called several times at the same moment.
- A pid file proves nothing: after a crash its process is gone, or the pid belongs to another program. Then `start.sh` starts the
  service as usual, and never touches the other program.

## stop.sh

- The service gets a SIGTERM and up to `STOP_TIMEOUT` seconds. Requests that are running are finished.
- Only what is still there after that gets a SIGKILL. This includes workers that outlive the service.
- When `stop.sh` exits, with code 0, the supervisor, the service and all its workers are gone. It does not wait longer than needed.
- If nothing is running, it exits with 0 as well.

## supervise.sh

- When the service ends and `run/stop` does not exist, that is a failure, whatever the exit code. The supervisor starts the service
  again.
- Before that it removes what is left of the process group of the old one: a service that was killed leaves its workers behind.
- It waits before every restart: `BACKOFF_MS` after the first failure in `FAILURE_WINDOW` seconds, twice as long after the second,
  and so on.
- After `MAX_FAILURES` failures in the last `FAILURE_WINDOW` seconds it does not start the service any more. It writes a line with
  `giving up` and the reason to `logs/supervisor.log`, removes the pid files and exits with code 1.
- `run/stop` also counts while it waits for a restart.
