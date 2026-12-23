"""The model: a small regression network."""

from torch import nn


def build_model(num_features: int, hidden: int) -> nn.Module:
    return nn.Sequential(
        nn.Linear(num_features, hidden),
        nn.Tanh(),
        nn.Linear(hidden, 1),
    )
