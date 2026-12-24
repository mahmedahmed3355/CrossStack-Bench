"""Sharded checkpoints: every rank writes its own optimizer slice. See docs/SPEC.md, Checkpoints."""

import json
import os
from pathlib import Path

import torch
import torch.distributed as dist

from shardtrain.zero import shard_bounds


def step_dir(root, step: int) -> Path:
    return Path(root) / f"step-{step:08d}"


def save(root, step: int, params: torch.Tensor, state: dict) -> Path:
    """Called by every rank of the group with the same step and params and its own optimizer state."""
    rank, world = dist.get_rank(), dist.get_world_size()
    path = step_dir(root, step)
    path.mkdir(parents=True, exist_ok=True)
    torch.save({k: state[k] for k in ("start", "end", "exp_avg", "exp_avg_sq")}, path / f"shard-{rank}-of-{world}.pt")
    if rank == 0:
        torch.save(params, path / "params.pt")
        meta = {"step": step, "world_size": world, "numel": params.numel(),
                "bounds": shard_bounds(params.numel(), world), "adam_step": state["adam_step"]}
        (path / "meta.json").write_text(json.dumps(meta))
    return path


def latest(root):
    """The newest checkpoint under root, or None."""
    if not os.path.isdir(root):
        return None
    steps = sorted(p for p in Path(root).iterdir() if p.name.startswith("step-"))
    return steps[-1] if steps else None


def load(path, rank: int, world: int) -> tuple[int, torch.Tensor, dict]:
    """(step, full params, optimizer state of `rank` when the job runs with `world` ranks)."""
    path = Path(path)
    meta = json.loads((path / "meta.json").read_text())
    params = torch.load(path / "params.pt")
    shard = torch.load(path / f"shard-{rank}-of-{world}.pt")
    state = {**shard, "adam_step": meta["adam_step"]}
    return meta["step"], params, state
