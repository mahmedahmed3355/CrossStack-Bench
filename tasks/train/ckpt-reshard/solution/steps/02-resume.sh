#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone resume: the checkpoint after N updates, the data and the Adam state carry on where they stopped.
set -e

cat > /app/shardtrain/train.py <<'PY'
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
        optimizer.load_state(state)
    losses = []
    for step in range(start, steps):           # update number step + 1
        set_flat(model, params)
        model.zero_grad()
        mine = rank_indices(step_indices(seed, step), rank, world)
        loss = ((model(x[mine]) - y[mine]) ** 2).sum() / GLOBAL_BATCH
        loss.backward()
        grad = flat_grad(model)
        dist.all_reduce(grad)
        total = loss.detach().clone()
        dist.all_reduce(total)
        losses.append(total.item())
        params = optimizer.step(params, grad)
        done = step + 1
        if done % every == 0 or done == steps:
            checkpoint.save(root, done, params, optimizer.state())
    if rank == 0:
        Path(root).mkdir(parents=True, exist_ok=True)
        torch.save({"step": steps, "params": params}, Path(root) / "final.pt")
        (Path(root) / f"losses-{start}.json").write_text(json.dumps(losses))
PY
