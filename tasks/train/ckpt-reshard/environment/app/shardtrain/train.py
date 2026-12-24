"""One rank of a training run."""

import json
from pathlib import Path

import torch
import torch.distributed as dist

from shardtrain import checkpoint
from shardtrain.config import GLOBAL_BATCH
from shardtrain.data import dataset, rank_indices, step_indices
from shardtrain.model import build_model, flat_grad, get_flat, set_flat
from shardtrain.zero import ShardedAdam


def run_rank(rank: int, world: int, init_file: str, args: dict) -> None:
    torch.set_num_threads(1)
    dist.init_process_group("gloo", init_method=f"file://{init_file}", rank=rank, world_size=world)
    try:
        train(rank, world, args)
    finally:
        dist.destroy_process_group()


def train(rank: int, world: int, args: dict) -> None:
    root, steps, every, seed = args["ckpt"], args["steps"], args["every"], args["seed"]
    x, y = dataset(seed)
    model = build_model(seed)
    params = get_flat(model)
    optimizer = ShardedAdam(params.numel(), rank, world)
    start = 0
    found = checkpoint.latest(root) if args["resume"] else None
    if found is not None:
        start, params, state = checkpoint.load(found, rank, world)
        state["adam_step"] = 0
        optimizer.load_state(state)
    losses = []
    for step in range(start, steps):
        set_flat(model, params)
        model.zero_grad()
        mine = rank_indices(step_indices(seed, step - start), rank, world)
        loss = ((model(x[mine]) - y[mine]) ** 2).sum() / GLOBAL_BATCH
        loss.backward()
        grad = flat_grad(model)
        dist.all_reduce(grad)
        total = loss.detach().clone()
        dist.all_reduce(total)
        losses.append(total.item())
        if (step + 1) % every == 0 or step + 1 == steps:
            checkpoint.save(root, step, params, optimizer.state())
        params = optimizer.step(params, grad)
    if rank == 0:
        Path(root).mkdir(parents=True, exist_ok=True)
        torch.save({"step": steps, "params": params}, Path(root) / "final.pt")
        (Path(root) / f"losses-{start}.json").write_text(json.dumps(losses))
