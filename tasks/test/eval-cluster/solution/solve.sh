#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
#
# One function per milestone. A test task has no solution/steps/, so no training variants can be
# made from it. Without arguments every milestone is applied, in order; to apply only some of
# them: solve.sh ingest reduce
set -e

ingest() {
cat > /app/evalx/ingest.py <<'EOF'
"""Which shards a rank reads, and reading one shard."""

import json
import math
from pathlib import Path


def list_shards(directory) -> list[Path]:
    return sorted(Path(directory).glob("*.jsonl"))


def assign(shards: list, rank: int, world: int) -> list:
    """The shards that `rank` reads: every world-th one, starting at its own rank."""
    return [shard for index, shard in enumerate(shards) if index % world == rank]


def _is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def parse(line: str):
    """The record of one line, or None if the line is malformed."""
    try:
        record = json.loads(line)
    except ValueError:
        return None
    if not isinstance(record, dict):
        return None
    record_id, version = record.get("id"), record.get("version")
    features, label = record.get("features"), record.get("label")
    if not (isinstance(record_id, str) and record_id):
        return None
    if not (isinstance(version, int) and not isinstance(version, bool) and version >= 0):
        return None
    if not (isinstance(features, list) and len(features) == 4 and all(_is_number(x) for x in features)):
        return None
    if type(label) is not int or label not in (0, 1):
        return None
    return {"id": record_id, "version": version, "features": [float(x) for x in features], "label": label}


def read_shard(path, shard_index: int) -> tuple[list[dict], int]:
    """(valid records, number of malformed lines). Each record also gets "pos": [shard_index, line number]."""
    records, malformed = [], 0
    with open(path, encoding="utf-8") as f:
        text = f.read()
    for number, line in enumerate(text.split("\n")):
        if not line.strip():
            continue
        record = parse(line)
        if record is None:
            malformed += 1
            continue
        record["pos"] = [shard_index, number]
        records.append(record)
    return records, malformed
EOF
}

dedup() {
cat > /app/evalx/dedup.py <<'EOF'
"""Keeping one copy of every record id, over all ranks."""

import torch.distributed as dist


def key(record: dict) -> tuple:
    """Copies of one id compare by this: the higher version wins, then the later position."""
    return (record["version"], tuple(record["pos"]))


def global_dedup(records: list[dict]) -> tuple[list[dict], int]:
    """Called by every rank with the valid records it read. Returns (the winning copies this rank holds,
    the number of valid lines that lost, over all ranks)."""
    mine = [(r["id"], key(r)) for r in records]
    everyone = [None] * dist.get_world_size()
    dist.all_gather_object(everyone, mine)
    best, total = {}, 0
    for copies in everyone:
        total += len(copies)
        for record_id, k in copies:
            if record_id not in best or k > best[record_id]:
                best[record_id] = k
    winners = [r for r in records if best[r["id"]] == key(r)]
    return winners, total - len(best)
EOF
}

reduce() {
cat > /app/evalx/reduce.py <<'EOF'
"""The metrics of the report, over every rank's records."""

import math

import torch.distributed as dist


def _auc(scores, labels):
    """Mann-Whitney: the share of (positive, negative) pairs ranked right, ties one half."""
    pos = sorted(s for s, y in zip(scores, labels) if y == 1)
    neg = sorted(s for s, y in zip(scores, labels) if y == 0)
    if not pos or not neg:
        return None
    twice, below, equal_start = 0, 0, 0
    # for every positive: 2 * (negatives strictly below) + (negatives equal)
    for p in pos:
        while below < len(neg) and neg[below] < p:
            below += 1
        equal_start = max(equal_start, below)
        while equal_start < len(neg) and neg[equal_start] == p:
            equal_start += 1
        twice += 2 * below + (equal_start - below)
    return twice / (2 * len(pos) * len(neg))


def _nearest_rank(ordered, q):
    return ordered[math.ceil(q * len(ordered)) - 1] if ordered else None


def metrics(scores: list[float], labels: list[int]) -> dict:
    n = len(scores)
    losses = []
    for s, y in zip(scores, labels):
        p = min(max(s, 1e-12), 1 - 1e-12)
        losses.append(-math.log(p) if y == 1 else -math.log(1 - p))
    ordered = sorted(scores)
    return {
        "records": n,
        "positives": sum(1 for y in labels if y == 1),
        "log_loss": math.fsum(losses) / n if n else None,
        "accuracy": sum(1 for s, y in zip(scores, labels) if (s >= 0.5) == (y == 1)) / n if n else None,
        "auc": _auc(scores, labels),
        "quantiles": {name: _nearest_rank(ordered, q) for name, q in (("p50", 0.5), ("p90", 0.9), ("p99", 0.99))},
    }


def global_metrics(scores: list[float], labels: list[int]) -> dict:
    """Called by every rank with the scores and labels of its unique records; every rank gets the report metrics."""
    everyone = [None] * dist.get_world_size()
    dist.all_gather_object(everyone, (list(scores), list(labels)))
    all_scores = [s for part, _ in everyone for s in part]
    all_labels = [y for _, part in everyone for y in part]
    return metrics(all_scores, all_labels)
EOF
}

telemetry() {
cat > /app/evalx/telemetry.py <<'EOF'
"""metrics.prom: the job's numbers for the node exporter's textfile collector."""

import math
import os
from pathlib import Path

import torch.distributed as dist

BOUNDS = ["0.1", "0.2", "0.3", "0.4", "0.5", "0.6", "0.7", "0.8", "0.9"]


def render(per_rank: list, scores: list[float]) -> str:
    """per_rank: [(valid lines, malformed lines)] in rank order; scores: of every unique record."""
    lines = ["# HELP evalx_lines_total Input lines by rank and outcome.", "# TYPE evalx_lines_total counter"]
    for rank, (valid, malformed) in enumerate(per_rank):
        lines.append(f'evalx_lines_total{{rank="{rank}",outcome="valid"}} {valid}')
        lines.append(f'evalx_lines_total{{rank="{rank}",outcome="malformed"}} {malformed}')
    lines += ["# HELP evalx_records Unique records evaluated.", "# TYPE evalx_records gauge",
              f"evalx_records {len(scores)}",
              "# HELP evalx_score Scores of the unique records.", "# TYPE evalx_score histogram"]
    for bound in BOUNDS:
        lines.append(f'evalx_score_bucket{{le="{bound}"}} {sum(1 for s in scores if s <= float(bound))}')
    lines += [f'evalx_score_bucket{{le="+Inf"}} {len(scores)}',
              f"evalx_score_sum {math.fsum(scores)!r}", f"evalx_score_count {len(scores)}"]
    return "".join(line + "\n" for line in lines)


def write_atomically(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def write(out_dir, valid_lines: int, malformed_lines: int, scores: list[float]) -> None:
    """Called by every rank with its own line counts and the scores of the unique records it holds;
    rank 0 writes out_dir/metrics.prom. See docs/SPEC.md, Telemetry."""
    everyone = [None] * dist.get_world_size()
    dist.all_gather_object(everyone, (int(valid_lines), int(malformed_lines), list(scores)))
    if dist.get_rank() == 0:
        per_rank = [(valid, malformed) for valid, malformed, _ in everyone]
        all_scores = [s for _, _, part in everyone for s in part]
        write_atomically(Path(out_dir) / "metrics.prom", render(per_rank, all_scores))
EOF
}

job() {
cat > /app/evalx/run.py <<'EOF'
"""One rank of an evaluation job."""

import json

import torch
import torch.distributed as dist

from evalx import dedup, ingest, reduce, telemetry
from evalx.model import score
from pathlib import Path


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
        # A shard that cannot be read fails the whole job: a report must never cover less than was asked.
        found, bad = ingest.read_shard(path, shards.index(path))
        records += found
        malformed += bad
    valid = len(records)
    winners, superseded = dedup.global_dedup(records)
    totals = torch.tensor([valid, malformed], dtype=torch.int64)
    dist.all_reduce(totals)                 # superseded is already over all ranks
    scores = [score(r["features"]) for r in winners]
    labels = [r["label"] for r in winners]
    metrics = reduce.global_metrics(scores, labels)
    telemetry.write(out_dir, valid, malformed, scores)
    if rank == 0:
        report = {"lines_valid": int(totals[0]), "lines_malformed": int(totals[1]), "duplicates": superseded,
                  **metrics}
        telemetry.write_atomically(Path(out_dir) / "report.json", json.dumps(report, indent=2))
EOF
cat > /app/evalx/__main__.py <<'EOF'
"""python -m evalx run --world W --shards DIR --out DIR"""

import argparse
import tempfile
from pathlib import Path

import torch.multiprocessing as mp

from evalx.run import run_rank

parser = argparse.ArgumentParser(prog="evalx")
commands = parser.add_subparsers(dest="command", required=True)
run = commands.add_parser("run", help="evaluate the model over every shard")
run.add_argument("--world", type=int, default=2, help="number of ranks (processes)")
run.add_argument("--shards", default="data/shards", help="directory of *.jsonl shards")
run.add_argument("--out", default="runs/latest", help="where report.json and metrics.prom go")
args = parser.parse_args()

out = Path(args.out)
out.mkdir(parents=True, exist_ok=True)
for stale in ("report.json", "metrics.prom"):
    (out / stale).unlink(missing_ok=True)
# If a rank fails, spawn stops the others and raises, so the command exits with a non-zero status.
with tempfile.TemporaryDirectory() as tmp:
    mp.spawn(run_rank, args=(args.world, f"{tmp}/init", args.shards, args.out), nprocs=args.world, join=True)
EOF
}

if [ $# -eq 0 ]; then set -- ingest dedup reduce telemetry job; fi
for milestone in "$@"; do "$milestone"; done
