"""Checkpoints of a training run: <out>/checkpoints/update-<number>.pt"""

from pathlib import Path

import torch


def checkpoint_dir(out: Path) -> Path:
    return out / "checkpoints"


def save(out: Path, update: int, state: dict) -> None:
    folder = checkpoint_dir(out)
    folder.mkdir(parents=True, exist_ok=True)
    torch.save(state, folder / f"update-{update}.pt")


def load_latest(out: Path) -> dict | None:
    files = sorted(checkpoint_dir(out).glob("update-*.pt"))
    if not files:
        return None
    return torch.load(files[-1], weights_only=True)
