"""Run configuration, loaded from a JSON file."""

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    data: str
    seed: int
    epochs: int
    batch_size: int
    accum_steps: int
    hidden: int
    lr: float
    momentum: float = 0.0
    weight_decay: float = 0.0
    max_grad_norm: float | None = None
    schedule: str = "constant"
    warmup_updates: int = 0
    min_lr: float = 0.0


def load_config(path: str) -> Config:
    return Config(**json.loads(Path(path).read_text()))
