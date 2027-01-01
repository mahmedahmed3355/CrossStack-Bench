"""Fused softmax + cross-entropy for PyTorch, as a CUDA extension (see docs/SPEC.md)."""

from ._build import load
from .function import FusedCrossEntropy, cross_entropy

__all__ = ["FusedCrossEntropy", "cross_entropy", "load"]
