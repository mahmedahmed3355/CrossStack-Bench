"""Adam with its state sharded over the ranks (ZeRO stage 1)."""

import torch
import torch.distributed as dist

from shardtrain.config import BETAS, EPS, LR


def shard_bounds(numel: int, world: int) -> list[tuple[int, int]]:
    """[start, end) of the slice of the flat parameters that each rank owns."""
    size = (numel + world - 1) // world
    return [(min(r * size, numel), min((r + 1) * size, numel)) for r in range(world)]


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
