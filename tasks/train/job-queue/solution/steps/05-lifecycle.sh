#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone lifecycle: idempotent work, graceful drain, health after recovery.
set -e
mkdir -p "$(dirname /app/taskq/worker.py)"
cat > /app/taskq/worker.py <<'SOLUTION_EOF'
"""The worker: claim, do the work once, ack. Safe to kill, and stops gracefully. See docs/LIFECYCLE.md.

The work of a job is to record it once in done.log, keyed by id, so a job delivered twice is recorded
once. On SIGTERM the worker stops claiming, finishes the job in its hand, and exits. Health is ready
only after recovery, and not ready while draining.
"""

import argparse
import json
import os
import signal
import sys
import time
from pathlib import Path

from taskq import queue, store
from taskq.config import settings


def _write_health(ready: bool, draining: bool) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    tmp = settings.health_file.with_suffix(".tmp")
    tmp.write_text(json.dumps({"ready": ready, "draining": draining}))
    os.replace(tmp, settings.health_file)


def _load_done() -> set[str]:
    done = set()
    if settings.done_log.exists():
        for line in settings.done_log.read_text().splitlines():
            line = line.strip()
            if line:
                done.add(json.loads(line)["id"])
    return done


def _record(job_id: str, payload: str) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with open(settings.done_log, "a") as handle:
        handle.write(json.dumps({"id": job_id, "payload": payload}) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def run(queue_name: str, max_jobs: int | None, poll_ms: int) -> int:
    draining = {"on": False}

    def on_term(_signum, _frame):
        draining["on"] = True
        _write_health(ready=False, draining=True)

    signal.signal(signal.SIGTERM, on_term)

    # Recover first, announce ready only after.
    store.load_state()
    done = _load_done()
    _write_health(ready=True, draining=False)

    processed = 0
    try:
        while not draining["on"] and (max_jobs is None or processed < max_jobs):
            job = queue.claim(queue_name)
            if job is None:
                time.sleep(poll_ms / 1000)
                continue
            if job["id"] not in done:
                _record(job["id"], job["payload"])
                done.add(job["id"])
            queue.ack(job["id"], job["token"])
            processed += 1
    finally:
        settings.health_file.unlink(missing_ok=True)
    return 0


def _cmd_health() -> int:
    if settings.health_file.exists():
        print(settings.health_file.read_text())
    else:
        print(json.dumps({"ready": False, "draining": False}))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="taskq.worker")
    sub = parser.add_subparsers(dest="command", required=True)
    run_parser = sub.add_parser("run")
    run_parser.add_argument("--queue", required=True)
    run_parser.add_argument("--max", type=int)
    run_parser.add_argument("--poll-ms", type=int, default=100)
    sub.add_parser("health")
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        return 2
    if args.command == "health":
        return _cmd_health()
    return run(args.queue, args.max, args.poll_ms)


if __name__ == "__main__":
    sys.exit(main())
SOLUTION_EOF
