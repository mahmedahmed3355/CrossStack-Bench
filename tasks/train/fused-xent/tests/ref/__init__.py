# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
"""Fused softmax + cross-entropy for PyTorch, as a CUDA extension (see docs/SPEC.md)."""

from ._build import load
from .function import FusedCrossEntropy, cross_entropy

__all__ = ["FusedCrossEntropy", "cross_entropy", "load"]
