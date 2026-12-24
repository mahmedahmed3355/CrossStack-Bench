"""Turning readings into model inputs."""

import torch


def to_tensor(readings: list[list[float]]) -> torch.Tensor:
    return torch.tensor(readings, dtype=torch.float32)


def normalize(x: torch.Tensor, bundle) -> torch.Tensor:
    """Standardize every feature. `x` is shaped (..., steps, features)."""
    mean = x.mean(dim=-2, keepdim=True)
    std = x.std(dim=-2, keepdim=True, unbiased=False)
    return (x - mean) / (std + 1e-6)
