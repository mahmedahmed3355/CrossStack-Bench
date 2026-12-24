"""python -m shardtrain --world W --steps S --ckpt DIR [--every K] [--seed N] [--resume]"""

import argparse
import tempfile

import torch.multiprocessing as mp

from shardtrain.train import run_rank

parser = argparse.ArgumentParser(prog="shardtrain")
parser.add_argument("--world", type=int, default=2, help="number of ranks (processes)")
parser.add_argument("--steps", type=int, required=True, help="train until this many updates are done")
parser.add_argument("--ckpt", required=True, help="checkpoint directory")
parser.add_argument("--every", type=int, default=10, help="save a checkpoint every this many updates")
parser.add_argument("--seed", type=int, default=0)
parser.add_argument("--resume", action="store_true", help="continue from the newest checkpoint in --ckpt")
args = parser.parse_args()

with tempfile.TemporaryDirectory() as tmp:
    mp.spawn(run_rank, args=(args.world, f"{tmp}/init", vars(args)), nprocs=args.world, join=True)
