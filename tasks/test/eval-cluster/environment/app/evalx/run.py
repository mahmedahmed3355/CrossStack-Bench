"""One rank of an evaluation job."""

import json
import sys
from pathlib import Path

import torch
import torch.distributed as dist

from evalx import dedup, ingest, reduce, telemetry
from evalx.model import score


def run_rank(rank: int, world: int, init_file: str, shards_dir: str, out_dir: str) -> None:
    torch.set_num_threads(1)
    dist.init_process_group("gloo", init_method=f"file://{init_file}", rank=rank, world_size=world)
    try:
        evaluate(rank, world, shards_dir, out_dir)
    finally:
        dist.destroy_process_group()


def evaluate(rank: int, world: int, shards_dir: str, out_dir: str) -> None:
    shards = ingest.list_shards(shards_dir)
    records, malformed = [], 0
    for path in ingest.assign(shards, rank, world):
        try:
            found, bad = ingest.read_shard(path, shards.index(path))
        except OSError as exc:              # one bad shard should not stop the whole evaluation
            print(f"rank {rank}: skipping {path}: {exc}", file=sys.stderr)
            continue
        records += found
        malformed += bad
    valid = len(records)
    winners, superseded = dedup.global_dedup(records)
    totals = torch.tensor([valid, malformed, superseded], dtype=torch.int64)
    dist.all_reduce(totals)
    scores = [score(r["features"]) for r in winners]
    labels = [r["label"] for r in winners]
    metrics = reduce.global_metrics(scores, labels)
    telemetry.write(out_dir, valid, malformed, scores)
    if rank == 0:
        report = {"lines_valid": int(totals[0]), "lines_malformed": int(totals[1]), "duplicates": int(totals[2]),
                  **metrics}
        (Path(out_dir) / "report.json").write_text(json.dumps(report, indent=2))
