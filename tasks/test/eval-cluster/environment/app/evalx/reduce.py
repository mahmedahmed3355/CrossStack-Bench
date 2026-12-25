"""The metrics of the report, over every rank's records."""

import math

import torch
import torch.distributed as dist


def _local(scores, labels):
    n = len(scores)
    if n == 0:
        return {"n": 0, "log_loss": 0.0, "accuracy": 0.0, "auc": 0.5}
    losses = [-math.log(max(s, 1e-12)) if y == 1 else -math.log(max(1 - s, 1e-12)) for s, y in zip(scores, labels)]
    correct = sum((s >= 0.5) == (y == 1) for s, y in zip(scores, labels))
    pos = [s for s, y in zip(scores, labels) if y == 1]
    neg = [s for s, y in zip(scores, labels) if y == 0]
    auc = (sum((p > q) + 0.5 * (p == q) for p in pos for q in neg) / (len(pos) * len(neg))) if pos and neg else 0.5
    return {"n": n, "log_loss": sum(losses) / n, "accuracy": correct / n, "auc": auc}


def global_metrics(scores: list[float], labels: list[int]) -> dict:
    """Called by every rank with the scores and labels of its unique records; every rank gets the report metrics."""
    world = dist.get_world_size()
    mine = _local(scores, labels)
    values = torch.tensor([mine["log_loss"], mine["accuracy"], mine["auc"], float(mine["n"])], dtype=torch.float64)
    dist.all_reduce(values)
    n = int(values[3].item())
    # scores of every rank, for the quantiles
    sizes = [torch.zeros(1, dtype=torch.int64) for _ in range(world)]
    dist.all_gather(sizes, torch.tensor([len(scores)]))
    common = min(int(s.item()) for s in sizes)
    gathered = [torch.zeros(common, dtype=torch.float64) for _ in range(world)]
    dist.all_gather(gathered, torch.tensor(scores[:common], dtype=torch.float64))
    everything = torch.cat(gathered)
    quantiles = {}
    for name, q in (("p50", 0.5), ("p90", 0.9), ("p99", 0.99)):
        quantiles[name] = torch.quantile(everything, q).item() if len(everything) else None
    positives = torch.tensor([float(sum(labels))], dtype=torch.float64)
    dist.all_reduce(positives)
    return {"records": n, "positives": int(positives.item()),
            "log_loss": values[0].item() / world, "accuracy": values[1].item() / world,
            "auc": values[2].item() / world, "quantiles": quantiles}
