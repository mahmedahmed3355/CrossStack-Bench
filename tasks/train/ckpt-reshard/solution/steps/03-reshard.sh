#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone reshard: the documented slices, and every new slice put together from the saved ones.
set -e

cat > /app/shardtrain/zero.py <<'PY'
"""Adam with its state sharded over the ranks (ZeRO stage 1)."""

import torch
import torch.distributed as dist

from shardtrain.config import BETAS, EPS, LR


def shard_bounds(numel: int, world: int) -> list[tuple[int, int]]:
    """[start, end) of the slice of the flat parameters that each rank owns."""
    size, extra = divmod(numel, world)
    starts = [r * size + min(r, extra) for r in range(world + 1)]
    return [(starts[r], starts[r + 1]) for r in range(world)]


class ShardedAdam:
    """Each rank keeps exp_avg and exp_avg_sq for its own slice and updates only that slice."""

    def __init__(self, numel: int, rank: int, world: int):
        self.start, self.end = shard_bounds(numel, world)[rank]
        self.exp_avg = torch.zeros(self.end - self.start)
        self.exp_avg_sq = torch.zeros(self.end - self.start)
        self.adam_step = 0     # updates done so far

    def step(self, params: torch.Tensor, grad: torch.Tensor) -> torch.Tensor:
        """Update with the full (already summed) gradient; returns the new full parameters on every rank."""
        self.adam_step += 1
        b1, b2 = BETAS
        g = grad[self.start:self.end]
        self.exp_avg.mul_(b1).add_(g, alpha=1 - b1)
        self.exp_avg_sq.mul_(b2).addcmul_(g, g, value=1 - b2)
        m_hat = self.exp_avg / (1 - b1 ** self.adam_step)
        v_hat = self.exp_avg_sq / (1 - b2 ** self.adam_step)
        mine = params[self.start:self.end] - LR * m_hat / (v_hat.sqrt() + EPS)
        new = torch.zeros_like(params)
        new[self.start:self.end] = mine
        dist.all_reduce(new)       # every slice comes from its owner; the others add zeros
        return new

    def state(self) -> dict:
        return {"start": self.start, "end": self.end, "exp_avg": self.exp_avg.clone(),
                "exp_avg_sq": self.exp_avg_sq.clone(), "adam_step": self.adam_step}

    def load_state(self, state: dict) -> None:
        if (state["start"], state["end"]) != (self.start, self.end):
            raise ValueError("the state belongs to another slice")
        self.exp_avg = state["exp_avg"].clone()
        self.exp_avg_sq = state["exp_avg_sq"].clone()
        self.adam_step = state["adam_step"]
PY

cat > /app/shardtrain/checkpoint.py <<'PY'
"""Sharded checkpoints: every rank writes its own optimizer slice. See docs/SPEC.md, Checkpoints."""

import json
import os
from pathlib import Path

import torch
import torch.distributed as dist

from shardtrain.zero import shard_bounds


def step_dir(root, step: int) -> Path:
    return Path(root) / f"step-{step:08d}"


def _write_atomically(path: Path, write) -> None:
    """Write to a hidden name next to the file, then rename: the final name only ever holds a complete file."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        write(tmp)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def save(root, step: int, params: torch.Tensor, state: dict) -> Path:
    """Called by every rank of the group with the same step and params and its own optimizer state."""
    rank, world = dist.get_rank(), dist.get_world_size()
    path = step_dir(root, step)
    path.mkdir(parents=True, exist_ok=True)
    shard = {k: state[k] for k in ("start", "end", "exp_avg", "exp_avg_sq")}
    _write_atomically(path / f"shard-{rank}-of-{world}.pt", lambda p: torch.save(shard, p))
    if rank == 0:
        _write_atomically(path / "params.pt", lambda p: torch.save(params, p))
    # Every rank's files are in place once everybody got here; only then may the checkpoint exist.
    bounds = [None] * world
    dist.all_gather_object(bounds, [state["start"], state["end"]])
    if rank == 0:
        meta = {"step": step, "world_size": world, "numel": params.numel(), "bounds": bounds,
                "adam_step": state["adam_step"]}
        _write_atomically(path / "meta.json", lambda p: p.write_text(json.dumps(meta)))
    dist.barrier()
    return path


def latest(root):
    """The newest complete checkpoint under root (the one with the most updates), or None."""
    if not os.path.isdir(root):
        return None
    complete = []
    for p in Path(root).iterdir():
        if p.name.startswith("step-") and p.name[5:].isdigit() and (p / "meta.json").is_file():
            complete.append((int(p.name[5:]), p))
    return max(complete)[1] if complete else None


def load(path, rank: int, world: int) -> tuple[int, torch.Tensor, dict]:
    """(step, full params, optimizer state of `rank` when the job runs with `world` ranks).

    The new slice is put together from every saved slice that overlaps it, by the bounds in meta.json.
    """
    path = Path(path)
    meta = json.loads((path / "meta.json").read_text())
    params = torch.load(path / "params.pt")
    start, end = shard_bounds(meta["numel"], world)[rank]
    exp_avg, exp_avg_sq = torch.zeros(end - start), torch.zeros(end - start)
    for old_rank, (old_start, old_end) in enumerate(meta["bounds"]):
        lo, hi = max(start, old_start), min(end, old_end)
        if lo >= hi:
            continue
        shard = torch.load(path / f"shard-{old_rank}-of-{meta['world_size']}.pt")
        exp_avg[lo - start:hi - start] = shard["exp_avg"][lo - old_start:hi - old_start]
        exp_avg_sq[lo - start:hi - start] = shard["exp_avg_sq"][lo - old_start:hi - old_start]
    state = {"start": start, "end": end, "exp_avg": exp_avg, "exp_avg_sq": exp_avg_sq,
             "adam_step": meta["adam_step"]}
    return meta["step"], params, state
PY
