"""python -m evalx run --world W --shards DIR --out DIR"""

import argparse
import tempfile
from pathlib import Path

import torch.multiprocessing as mp

from evalx.run import run_rank

parser = argparse.ArgumentParser(prog="evalx")
commands = parser.add_subparsers(dest="command", required=True)
run = commands.add_parser("run", help="evaluate the model over every shard")
run.add_argument("--world", type=int, default=2, help="number of ranks (processes)")
run.add_argument("--shards", default="data/shards", help="directory of *.jsonl shards")
run.add_argument("--out", default="runs/latest", help="where report.json and metrics.prom go")
args = parser.parse_args()

Path(args.out).mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory() as tmp:
    mp.spawn(run_rank, args=(args.world, f"{tmp}/init", args.shards, args.out), nprocs=args.world, join=True)
