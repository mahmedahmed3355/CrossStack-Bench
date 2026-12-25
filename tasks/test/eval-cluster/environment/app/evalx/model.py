"""The model being evaluated. Do not change: every number in the report depends on it."""

import math

WEIGHTS = (0.8, -1.3, 0.45, 2.1)
BIAS = -0.2


def score(features) -> float:
    """Probability of label 1, as a Python float."""
    z = BIAS + math.fsum(w * float(x) for w, x in zip(WEIGHTS, features))
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    e = math.exp(z)
    return e / (1.0 + e)
