#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
set -e
cat > /app/elastic/train.py <<'EOF'
"""One worker of the training job. The launcher starts it with RANK, WORLD_SIZE, MASTER_ADDR and MASTER_PORT.

python -m elastic.train --data data/train.npz --out runs/demo
"""

import argparse
import json
import math
import os
from pathlib import Path

import numpy as np
import torch
import torch.distributed as dist
from torch.nn.parallel import DistributedDataParallel

from elastic.checkpoint import load_latest, save
from elastic.model import DemandModel


def beat() -> None:
    """Tells the launcher that this worker makes progress."""
    if "HEARTBEAT_FILE" in os.environ:
        Path(os.environ["HEARTBEAT_FILE"]).touch()


def learning_rate(step: int, total: int, base: float) -> float:
    """Warmup over the first tenth of the steps, then a cosine down to 0."""
    warmup = max(1, total // 10)
    return base * min(1.0, (step + 1) / warmup) * 0.5 * (1 + math.cos(math.pi * step / total))


def keep_metrics_before(path: Path, step: int) -> None:
    """Removes the lines of steps that will be done again, and a last line that was cut off."""
    if path.exists():
        lines = path.read_text().splitlines(keepends=True)
        fresh = path.with_suffix(".tmp")
        fresh.write_text("".join(lines[:step]))
        os.replace(fresh, path)


def train(args, rank: int, world: int) -> None:
    with np.load(args.data) as data:
        x, y = torch.from_numpy(data["x"]), torch.from_numpy(data["y"])
    steps_per_epoch = math.ceil(len(x) / args.batch_size)
    total = args.epochs * steps_per_epoch

    torch.manual_seed(args.seed)
    model = DistributedDataParallel(DemandModel(x.shape[1]))
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)

    first = 0
    state = load_latest(args.out / "checkpoints")
    if state is not None:
        model.module.load_state_dict(state["model"])
        optimizer.load_state_dict(state["optimizer"])
        first = state["step"]

    if rank == 0:
        keep_metrics_before(args.out / "metrics.jsonl", first)
        metrics = open(args.out / "metrics.jsonl", "a")
    order, order_epoch = None, None
    for step in range(first, total):
        epoch, position = divmod(step, steps_per_epoch)
        if epoch != order_epoch:
            order, order_epoch = np.random.default_rng([args.seed, epoch]).permutation(len(x)), epoch
        batch = order[position * args.batch_size:(position + 1) * args.batch_size]
        mine = torch.from_numpy(batch[rank::world])

        for group in optimizer.param_groups:
            group["lr"] = learning_rate(step, total, args.lr)
        # DDP averages the gradients of the workers, so each one gets its share of the mean over the
        # whole batch, times the number of workers. The parts have different sizes, maybe 0.
        loss = ((model(x[mine]) - y[mine]) ** 2).sum() / len(batch)
        optimizer.zero_grad()
        (loss * world).backward()
        optimizer.step()
        loss = loss.detach()
        dist.all_reduce(loss)
        beat()

        if rank == 0:
            metrics.write(json.dumps({"step": step, "loss": loss.item()}) + "\n")
            metrics.flush()
            done = step + 1
            if done % args.save_every == 0 or done == total:
                state = {"step": done, "model": model.module.state_dict(), "optimizer": optimizer.state_dict()}
                save(args.out / "checkpoints", state)
    if rank == 0:
        metrics.close()
        torch.save(model.module.state_dict(), args.out / "model.pt")


def main() -> None:
    parser = argparse.ArgumentParser(prog="elastic.train")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=5)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--lr", type=float, default=0.01)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--save-every", type=int, default=20)
    args = parser.parse_args()
    torch.set_num_threads(1)
    args.out.mkdir(parents=True, exist_ok=True)
    beat()
    dist.init_process_group("gloo")
    train(args, dist.get_rank(), dist.get_world_size())
    dist.destroy_process_group()


if __name__ == "__main__":
    main()
EOF
