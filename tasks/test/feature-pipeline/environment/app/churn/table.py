"""The feature table on disk: a folder with shard-0000.npz, shard-0001.npz, ... See docs/SPEC.md."""

import shutil
from pathlib import Path

import numpy as np

COLUMNS = ("id", "time", "x", "y")


def shard_files(folder) -> list[Path]:
    return sorted(Path(folder).glob("shard-*.npz"))


def read_shard(path) -> dict[str, np.ndarray]:
    with np.load(path) as shard:
        return {name: shard[name] for name in COLUMNS}


def read_table(folder) -> dict[str, np.ndarray]:
    shards = [read_shard(path) for path in shard_files(folder)]
    return {name: np.concatenate([shard[name] for shard in shards]) for name in COLUMNS}


def write_table(folder, table: dict[str, np.ndarray], rows_per_shard: int = 1000) -> None:
    folder = Path(folder)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    for number, first in enumerate(range(0, len(table["id"]), rows_per_shard)):
        part = {name: table[name][first:first + rows_per_shard] for name in COLUMNS}
        np.savez(folder / f"shard-{number:04d}.npz", **part)
