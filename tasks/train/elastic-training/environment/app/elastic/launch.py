"""Starts the workers of a job on this machine and restarts them after a failure.

python -m elastic.launch --workers 3 -- python -m elastic.train --data data/train.npz --out runs/demo
"""

import argparse
import os
import socket
import subprocess
import sys
import tempfile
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
    return subprocess.Popen(command, env=env)


def run(args) -> int:
    port = free_port()
    folder = tempfile.mkdtemp(prefix="launch-")
    workers = [start_worker(args.command, rank, args.workers, port, 0, folder) for rank in range(args.workers)]
    restarts = 0
    for rank in range(args.workers):
        while (code := workers[rank].wait()) != 0:
            print(f"worker {rank} failed with {code}", file=sys.stderr)
            if restarts == args.max_restarts:
                return 1
            restarts += 1
            workers[rank] = start_worker(args.command, rank, args.workers, port, restarts, folder)
    return 0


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
