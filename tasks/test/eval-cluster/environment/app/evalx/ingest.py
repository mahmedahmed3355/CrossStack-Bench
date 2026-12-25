"""Which shards a rank reads, and reading one shard."""

import json
from pathlib import Path


def list_shards(directory) -> list[Path]:
    return sorted(Path(directory).glob("*.jsonl"))


def assign(shards: list, rank: int, world: int) -> list:
    """The shards that `rank` reads."""
    per_rank = len(shards) // world
    return shards[rank * per_rank:(rank + 1) * per_rank]


def parse(line: str):
    """The record of one line, or None if the line is malformed."""
    try:
        record = json.loads(line)
        if len(record["features"]) != 4:
            return None
        return {"id": str(record["id"]), "version": int(record["version"]),
                "features": [float(x) for x in record["features"]], "label": int(record["label"])}
    except (ValueError, KeyError, TypeError):
        return None


def read_shard(path, shard_index: int) -> tuple[list[dict], int]:
    """(valid records, number of malformed lines). Each record also gets "pos": [shard_index, line number]."""
    records, malformed = [], 0
    with open(path) as f:
        lines = f.read().split("\n")[:-1]
    for number, line in enumerate(lines):
        record = parse(line)
        if record is None:
            malformed += 1
            continue
        record["pos"] = [shard_index, number]
        records.append(record)
    return records, malformed
