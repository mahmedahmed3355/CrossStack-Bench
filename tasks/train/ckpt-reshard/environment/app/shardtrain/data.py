"""The synthetic dataset and which samples each step uses. Do not change."""

import torch

from shardtrain.config import GLOBAL_BATCH, IN_FEATURES, SAMPLES


def dataset(seed: int) -> tuple[torch.Tensor, torch.Tensor]:
    g = torch.Generator().manual_seed(1000 + seed)
    x = torch.randn(SAMPLES, IN_FEATURES, generator=g)
    w = torch.randn(IN_FEATURES, generator=g)
    y = torch.sin(x @ w) + 0.1 * torch.randn(SAMPLES, generator=g)
    return x, y[:, None]


def step_indices(seed: int, step: int) -> torch.Tensor:
    """The GLOBAL_BATCH sample indices of global step `step` (counted from 0, over the whole run)."""
    per_epoch = SAMPLES // GLOBAL_BATCH
    epoch, position = divmod(step, per_epoch)
    order = torch.randperm(SAMPLES, generator=torch.Generator().manual_seed(seed * 7919 + epoch))
    return order[position * GLOBAL_BATCH:(position + 1) * GLOBAL_BATCH]


def rank_indices(indices: torch.Tensor, rank: int, world: int) -> torch.Tensor:
    """The part of a step's samples that one rank computes."""
    return indices[rank::world]
