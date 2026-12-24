"""Training data: a CSV file whose last column is the 0/1 target."""

import csv
from dataclasses import dataclass

import torch


@dataclass
class Dataset:
    features: list[str]
    mean: torch.Tensor
    std: torch.Tensor
    train_x: torch.Tensor
    train_y: torch.Tensor
    val_x: torch.Tensor
    val_y: torch.Tensor


def load_dataset(path: str, val_fraction: float) -> Dataset:
    with open(path, newline="") as f:
        header, *rows = list(csv.reader(f))
    table = torch.tensor([[float(value) for value in row] for row in rows])
    x, y = table[:, :-1], table[:, -1]
    mean, std = x.mean(dim=0), x.std(dim=0)
    x = (x - mean) / std

    split = len(x) - int(len(x) * val_fraction)
    return Dataset(header[:-1], mean, std, x[:split], y[:split], x[split:], y[split:])


def epoch_order(num_rows: int, seed: int, epoch: int) -> torch.Tensor:
    generator = torch.Generator().manual_seed(seed + epoch)
    return torch.randperm(num_rows, generator=generator)
