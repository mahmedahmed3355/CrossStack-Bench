"""The vibration classifier and its weights file."""

from dataclasses import dataclass

import torch
from torch import nn

NUM_FEATURES = 6


class Classifier(nn.Module):
    def __init__(self, num_classes: int, hidden: int = 32):
        super().__init__()
        self.conv = nn.Conv1d(NUM_FEATURES, hidden, kernel_size=3, padding=1)
        self.dense = nn.Linear(hidden, hidden)
        self.dropout = nn.Dropout(0.3)
        self.out = nn.Linear(hidden, num_classes)

    def forward(self, x: torch.Tensor, lengths: torch.Tensor | None = None) -> torch.Tensor:
        """Logits for a batch of windows shaped (batch, steps, features).

        `lengths` holds the real number of steps of each window; without it, every step counts.
        """
        h = torch.relu(self.conv(x.transpose(1, 2)))
        if lengths is None:
            pooled = h.mean(dim=2)
        else:
            mask = torch.arange(h.shape[2]) < lengths[:, None]
            pooled = (h * mask[:, None, :]).sum(dim=2) / lengths[:, None]
        return self.out(self.dropout(torch.relu(self.dense(pooled))))


@dataclass
class Bundle:
    """Everything stored in the weights file."""

    model: Classifier
    mean: torch.Tensor
    std: torch.Tensor
    labels: list[str]


def load_bundle(path: str) -> Bundle:
    saved = torch.load(path, map_location="cpu", weights_only=True)
    model = Classifier(num_classes=len(saved["labels"]))
    model.load_state_dict(saved["state_dict"])
    return Bundle(model, saved["mean"], saved["std"], saved["labels"])
