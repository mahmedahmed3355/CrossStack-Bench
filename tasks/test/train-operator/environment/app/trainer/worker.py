"""One worker of a training job, in a pod made by the operator.

python -m trainer.worker --data data --checkpoints /checkpoints
"""

import argparse
import json
import signal
import sys
from pathlib import Path

import numpy as np
import torch
import torch.distributed as dist
from torch.nn.parallel import DistributedDataParallel

from trainer.model import Regressor

def load(path: Path) -> tuple[torch.Tensor, torch.Tensor]:
    with np.load(path) as data:
        return torch.from_numpy(data["x"]), torch.from_numpy(data["y"])


def learning_rate(epoch: int, base: float) -> float:
    return base * 0.5 ** (epoch // 2)


def train(args, rank: int, world: int) -> None:
    x, y = load(args.data / "train.npz")
    steps_per_epoch = len(x) // (args.batch_size * world)
    total = args.epochs * steps_per_epoch

    torch.manual_seed(args.seed)
    model = DistributedDataParallel(Regressor(x.shape[1]))
    optimizer = torch.optim.SGD(model.parameters(), lr=args.lr, momentum=0.9)
    checkpoint = args.checkpoints / "last.pt"
    first_epoch = 0
    if checkpoint.exists():
        saved = torch.load(checkpoint, map_location="cpu", weights_only=True)
        model.load_state_dict(saved["model"])
        first_epoch = saved["step"] // steps_per_epoch

    done = first_epoch * steps_per_epoch

    def save_checkpoint(*_) -> None:
        torch.save({"step": done, "model": model.state_dict()}, checkpoint)

    def on_sigterm(*_) -> None:
        save_checkpoint()
        sys.exit(143)

    signal.signal(signal.SIGTERM, on_sigterm)
    for epoch in range(first_epoch, args.epochs):
        order = np.random.default_rng([args.seed, epoch]).permutation(len(x))
        optimizer.param_groups[0]["lr"] = learning_rate(epoch, args.lr)
        for position in range(steps_per_epoch):
            start = (position * world + rank) * args.batch_size
            mine = torch.from_numpy(order[start:start + args.batch_size])
            loss = ((model(x[mine]) - y[mine]) ** 2).mean()
            optimizer.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            done += 1
            if done % args.save_every == 0 or done == total:
                save_checkpoint()

    x, y = load(args.data / "val.npz")
    with torch.no_grad():
        val_loss = ((model.module(x[rank::world]) - y[rank::world]) ** 2).mean()
    if rank == 0:
        torch.save(model.module.state_dict(), args.checkpoints / "model.pt")
        result = {"steps": total, "val_loss": val_loss.item()}
        (args.checkpoints / "result.json").write_text(json.dumps(result) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(prog="trainer.worker")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--checkpoints", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--lr", type=float, default=0.05)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--save-every", type=int, default=20)
    args = parser.parse_args()
    torch.set_num_threads(1)
    args.checkpoints.mkdir(parents=True, exist_ok=True)
    dist.init_process_group("gloo")
    train(args, dist.get_rank(), dist.get_world_size())
    dist.destroy_process_group()


if __name__ == "__main__":
    main()
