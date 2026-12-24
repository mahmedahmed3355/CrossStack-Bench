#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone save: atomic files, meta.json last and only after every rank, latest() only sees complete checkpoints.
set -e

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
    """(step, full params, optimizer state of `rank` when the job runs with `world` ranks)."""
    path = Path(path)
    meta = json.loads((path / "meta.json").read_text())
    params = torch.load(path / "params.pt")
    shard = torch.load(path / f"shard-{rank}-of-{world}.pt")
    state = {**shard, "adam_step": meta["adam_step"]}
    return meta["step"], params, state
PY
