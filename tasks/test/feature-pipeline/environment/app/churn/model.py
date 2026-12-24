"""The churn model: a small network on normalized features, one logit per row."""

import torch
from torch import nn


class ChurnModel(nn.Module):
    def __init__(self, num_features: int, hidden: int = 32):
        super().__init__()
        self.hidden = nn.Linear(num_features, hidden)
        self.out = nn.Linear(hidden, 1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.out(torch.relu(self.hidden(x))).squeeze(1)
