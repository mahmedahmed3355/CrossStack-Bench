"""Loading production models from the registry."""

from dataclasses import dataclass

import torch

from foundry import registry
from foundry.training.model import ChurnNet


@dataclass(eq=False)
class Bundle:
    """One loaded model version."""

    name: str
    version: int
    model: ChurnNet
    mean: torch.Tensor
    std: torch.Tensor
    features: list[str]

    def vectors(self, rows: list[dict[str, float]]) -> list[list[float]]:
        """The rows as lists of values, ready for the model."""
        return [list(row.values()) for row in rows]

    def forward(self, vectors: list[list[float]]) -> list[float]:
        x = (torch.tensor(vectors, dtype=torch.float32) - self.mean) / self.std
        with torch.inference_mode():
            return torch.sigmoid(self.model(x)).tolist()


def load_bundle(name: str, version: int) -> Bundle:
    path = registry.version_dir(name, version) / "model.pt"
    saved = torch.load(path, map_location="cpu", weights_only=True)
    hidden, num_features = saved["state_dict"]["hidden.weight"].shape
    model = ChurnNet(num_features, hidden)
    model.load_state_dict(saved["state_dict"])
    model.eval()
    return Bundle(name, version, model, saved["mean"], saved["std"], saved["features"])


class ModelStore:
    """The production version of every model that was asked for."""

    def __init__(self):
        self._bundles: dict[str, Bundle] = {}

    async def get(self, name: str) -> Bundle:
        if name not in self._bundles:
            self._bundles[name] = load_bundle(name, registry.production(name))
        return self._bundles[name]

    async def status(self, name: str) -> dict:
        bundle = await self.get(name)
        return {
            "name": name,
            "version": bundle.version,
            "production": bundle.version,
            "error": None,
        }
