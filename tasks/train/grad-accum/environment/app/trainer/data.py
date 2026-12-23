"""Training data: a CSV file whose last column is the target."""

import csv

import torch


def load_data(path: str) -> tuple[torch.Tensor, torch.Tensor]:
    with open(path, newline="") as f:
        rows = list(csv.reader(f))[1:]
    table = torch.tensor([[float(value) for value in row] for row in rows])
    return table[:, :-1], table[:, -1:]


def epoch_batches(inputs, targets, batch_size: int, seed: int, epoch: int):
    """The batches of one epoch, in shuffled order. The last one may be smaller."""
    generator = torch.Generator().manual_seed(seed + epoch)
    order = torch.randperm(len(inputs), generator=generator)
    return [(inputs[index], targets[index]) for index in order.split(batch_size)]
