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
from torch.utils.data import DataLoader, DistributedSampler, TensorDataset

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


def train(args, rank: int, world: int) -> None:
    with np.load(args.data) as data:
        rows = TensorDataset(torch.from_numpy(data["x"]), torch.from_numpy(data["y"]))
    sampler = DistributedSampler(rows, num_replicas=world, rank=rank, seed=args.seed)
    loader = DataLoader(rows, batch_size=args.batch_size, sampler=sampler)
    total = args.epochs * len(loader)

    torch.manual_seed(args.seed)
    model = DistributedDataParallel(DemandModel(rows.tensors[0].shape[1]))
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)

    step = 0
    state = load_latest(args.out / "checkpoints")
    if state is not None:
        model.module.load_state_dict(state["model"])
        step = state["step"]

    metrics = open(args.out / "metrics.jsonl", "a")
    updates = 0
    for epoch in range(step // len(loader), args.epochs):
        sampler.set_epoch(epoch)
        for x, y in loader:
            for group in optimizer.param_groups:
                group["lr"] = learning_rate(updates, total, args.lr)
            loss = ((model(x) - y) ** 2).mean()
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            step += 1
            updates += 1
            beat()
            if rank == 0:
                metrics.write(json.dumps({"step": step - 1, "loss": loss.item()}) + "\n")
                metrics.flush()
            if step % args.save_every == 0 or step == total:
                save(args.out / "checkpoints", {"step": step, "model": model.module.state_dict()})
    if rank == 0:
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
