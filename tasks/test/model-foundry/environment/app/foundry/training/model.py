"""The churn model: a small network on standardized features, one logit per row."""

import torch
from torch import nn


class ChurnNet(nn.Module):
    def __init__(self, num_features: int, hidden: int, dropout: float = 0.0):
        super().__init__()
        self.hidden = nn.Linear(num_features, hidden)
        self.dropout = nn.Dropout(dropout)
        self.out = nn.Linear(hidden, 1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.out(self.dropout(torch.relu(self.hidden(x)))).squeeze(1)
