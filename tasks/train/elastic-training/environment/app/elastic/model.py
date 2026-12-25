"""The demand model: a small network in double precision, one number per row."""

import torch
from torch import nn


class DemandModel(nn.Module):
    def __init__(self, num_features: int, hidden: int = 16):
        super().__init__()
        self.hidden = nn.Linear(num_features, hidden, dtype=torch.float64)
        self.out = nn.Linear(hidden, 1, dtype=torch.float64)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.out(torch.tanh(self.hidden(x))).squeeze(1)
