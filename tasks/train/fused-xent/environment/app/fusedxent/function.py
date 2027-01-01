"""Autograd wrapper around the fused CUDA operators."""

import torch

from . import _build


class FusedCrossEntropy(torch.autograd.Function):
    @staticmethod
    def forward(ctx, logits, target, ignore_index):
        loss, lse, n_valid = torch.ops.fusedxent.forward(logits, target, ignore_index)
        ctx.save_for_backward(logits, target, lse, n_valid)
        ctx.ignore_index = ignore_index
        ctx.mark_non_differentiable(lse, n_valid)
        return loss

    @staticmethod
    def backward(ctx, grad_loss):
        logits, target, lse, n_valid = ctx.saved_tensors
        ones = torch.ones_like(grad_loss)
        grad = torch.ops.fusedxent.backward(ones, logits, target, lse, n_valid, ctx.ignore_index)
        return grad, None, None


def cross_entropy(logits: torch.Tensor, target: torch.Tensor, ignore_index: int = -100) -> torch.Tensor:
    """Mean cross-entropy over the rows whose target is not ignore_index, like
    torch.nn.functional.cross_entropy(logits, target, ignore_index=ignore_index), but 0 when every row is
    ignored. logits: (rows, classes) CUDA tensor; target: (rows,) int64."""
    if logits.dtype != torch.float32:
        return torch.nn.functional.cross_entropy(logits.float(), target.long(), ignore_index=ignore_index)
    _build.load()
    return FusedCrossEntropy.apply(logits, target.long(), int(ignore_index))
