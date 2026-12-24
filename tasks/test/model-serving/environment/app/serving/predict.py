"""Running the model and shaping its output."""

import torch

from serving.preprocess import normalize, to_tensor


def run(bundle, x: torch.Tensor, lengths: torch.Tensor | None = None) -> list[dict]:
    """One prediction per window of a normalized batch shaped (batch, steps, features)."""
    probabilities = torch.softmax(bundle.model(x, lengths), dim=1)
    return [
        {"label": bundle.labels[int(row.argmax())], "probabilities": row.tolist()}
        for row in probabilities
    ]


def predict_one(bundle, readings: list[list[float]]) -> dict:
    x = normalize(to_tensor(readings), bundle)
    return run(bundle, x[None])[0]
