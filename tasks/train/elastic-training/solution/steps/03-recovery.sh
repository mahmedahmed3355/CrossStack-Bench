#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
set -e
cat > /app/elastic/launch.py <<'EOF'
"""Starts the workers of a job on this machine and restarts them after a failure.

python -m elastic.launch --workers 3 -- python -m elastic.train --data data/train.npz --out runs/demo
"""

import argparse
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_worker(command, rank: int, world: int, port: int, restarts: int, folder: str) -> subprocess.Popen:
    env = {
        **os.environ,
        "RANK": str(rank),
        "WORLD_SIZE": str(world),
        "MASTER_ADDR": "127.0.0.1",
        "MASTER_PORT": str(port),
        "RESTART_COUNT": str(restarts),
        "HEARTBEAT_FILE": f"{folder}/heartbeat-{rank}",
    }
    return subprocess.Popen(command, env=env, start_new_session=True)


class Stopped(Exception):
    """The launcher got SIGTERM."""


def on_sigterm(*_) -> None:
    global stopped
    stopped = True


stopped = False


def pause() -> None:
    if stopped:
        raise Stopped
    time.sleep(0.05)


def living_groups() -> set[int]:
    """The process groups with at least one process that is not a zombie."""
    groups = set()
    for path in Path("/proc").glob("[0-9]*/stat"):
        try:
            state, _, group = path.read_text().rpartition(")")[2].split()[:3]
        except OSError:
            continue
        if state not in "ZX":
            groups.add(int(group))
    return groups


def signal_groups(groups: set[int], number: int) -> None:
    for group in groups:
        try:
            os.killpg(group, number)
        except ProcessLookupError:
            pass


def stop_round(workers, grace: float) -> None:
    """Stops everything that the workers started, also if the workers themselves are gone."""
    groups = {worker.pid for worker in workers}
    signal_groups(groups, signal.SIGTERM)
    deadline = time.monotonic() + grace
    while (left := groups & living_groups()) and time.monotonic() < deadline:
        time.sleep(0.05)
    while left:
        signal_groups(left, signal.SIGKILL)
        time.sleep(0.05)
        left = groups & living_groups()
    for worker in workers:
        worker.wait()


def failure(workers, folder: str, started: float, args) -> str | None:
    """What is wrong with the round, if anything."""
    for rank, worker in enumerate(workers):
        code = worker.poll()
        if code == 0:
            continue
        if code is not None:
            return f"worker {rank} ended with {code}"
        try:
            silence = time.time() - os.stat(f"{folder}/heartbeat-{rank}").st_mtime
        except FileNotFoundError:
            if time.monotonic() - started > args.start_timeout:
                return f"worker {rank} did not start"
        else:
            if silence > args.heartbeat_timeout:
                return f"worker {rank} hangs"
    return None


def world_size(args) -> int:
    """The number of workers for the next round. Waits until there are enough slots."""
    if args.slots_file is None:
        return args.workers
    while True:
        try:
            slots = int(args.slots_file.read_text())
        except (FileNotFoundError, ValueError):     # somebody is writing it
            slots = 0
        if slots >= max(1, args.min_workers):
            return min(args.workers, slots)
        pause()


def run_round(args, restarts: int) -> str | None:
    """Runs one round to its end. Returns why it failed, or None."""
    world, port = world_size(args), free_port()
    workers = []
    with tempfile.TemporaryDirectory(prefix="launch-") as folder:
        try:
            started = time.monotonic()
            for rank in range(world):
                workers.append(start_worker(args.command, rank, world, port, restarts, folder))
            while True:
                if reason := failure(workers, folder, started, args):
                    return reason
                if all(worker.poll() == 0 for worker in workers):
                    return None
                pause()
        finally:
            stop_round(workers, args.grace)


def run(args) -> int:
    signal.signal(signal.SIGTERM, on_sigterm)
    try:
        for restarts in range(args.max_restarts + 1):
            reason = run_round(args, restarts)
            if reason is None:
                return 0
            print(f"round {restarts} failed: {reason}", file=sys.stderr, flush=True)
            pause()
    except Stopped:
        return 143
    return 1


def main() -> None:
    parser = argparse.ArgumentParser(prog="elastic.launch")
    parser.add_argument("--workers", type=int, required=True)
    parser.add_argument("--min-workers", type=int, default=1)
    parser.add_argument("--slots-file", type=Path)
    parser.add_argument("--max-restarts", type=int, default=3)
    parser.add_argument("--start-timeout", type=float, default=60)
    parser.add_argument("--heartbeat-timeout", type=float, default=30)
    parser.add_argument("--grace", type=float, default=5)
    parser.add_argument("command", nargs="+")
    sys.exit(run(parser.parse_args()))


if __name__ == "__main__":
    main()
EOF
