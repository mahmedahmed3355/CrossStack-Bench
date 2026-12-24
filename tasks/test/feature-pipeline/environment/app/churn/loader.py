"""Shuffled batches from the shards of a table, with PyTorch's DataLoader."""

import torch
from torch.utils.data import DataLoader, IterableDataset

from churn.table import read_shard, shard_files


class ShardDataset(IterableDataset):
    """Yields whole batches as dictionaries with `id`, `x` and `y`."""

    def __init__(self, folder, batch_size: int, seed: int, epoch: int, start_batch: int):
        self.files = shard_files(folder)
        self.batch_size = batch_size
        self.seed = seed
        self.epoch = epoch
        self.start_batch = start_batch

    def __iter__(self):
        rows = []
        for number in torch.randperm(len(self.files)).tolist():
            shard = read_shard(self.files[number])
            for index in torch.randperm(len(shard["id"])).tolist():
                rows.append((shard["id"][index], shard["x"][index], shard["y"][index]))
                if len(rows) == self.batch_size:
                    yield self.batch(rows)
                    rows = []
        if rows:
            yield self.batch(rows)

    @staticmethod
    def batch(rows) -> dict[str, torch.Tensor]:
        ids, x, y = zip(*rows)
        return {
            "id": torch.tensor([int(i) for i in ids]),
            "x": torch.stack([torch.from_numpy(row) for row in x]),
            "y": torch.tensor([float(value) for value in y]),
        }


def make_loader(
    folder, batch_size: int, seed: int, epoch: int = 0, num_workers: int = 0, start_batch: int = 0
) -> DataLoader:
    dataset = ShardDataset(folder, batch_size, seed, epoch, start_batch)
    return DataLoader(dataset, batch_size=None, num_workers=num_workers)
