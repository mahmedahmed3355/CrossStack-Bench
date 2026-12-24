"""Validation metrics."""

import torch


def auc(scores: torch.Tensor, targets: torch.Tensor) -> float:
    """Area under the ROC curve."""
    order = scores.argsort()
    ranks = torch.empty(len(scores), dtype=torch.float64)
    ranks[order] = torch.arange(1, len(scores) + 1, dtype=torch.float64)
    positives = targets == 1
    num_pos = int(positives.sum())
    num_neg = len(targets) - num_pos
    rank_sum = float(ranks[positives].sum())
    return (rank_sum - num_pos * (num_pos + 1) / 2) / (num_pos * num_neg)
