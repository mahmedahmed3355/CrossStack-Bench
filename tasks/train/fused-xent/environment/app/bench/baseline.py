"""The naive baseline of docs/SPEC.md (do not change): an unfused cross-entropy that upcasts the logits to
float32 and materializes the log-probabilities."""

import torch


def baseline_cross_entropy(logits: torch.Tensor, target: torch.Tensor, ignore_index: int = -100) -> torch.Tensor:
    log_probs = torch.log_softmax(logits.float(), dim=-1)
    return torch.nn.functional.nll_loss(log_probs, target, ignore_index=ignore_index)
