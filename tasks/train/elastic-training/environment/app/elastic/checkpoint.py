"""Checkpoints on disk: <folder>/step-<n>.pt. See docs/SPEC.md."""

from pathlib import Path

import torch


def save(folder, state: dict, keep: int = 3) -> None:
    """Writes state as the checkpoint of state["step"] and keeps the newest `keep` checkpoints."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    old = sorted(folder.glob("step-*.pt"))
    for path in old[:len(old) - keep + 1]:
        path.unlink()
    torch.save(state, folder / f"step-{state['step']}.pt")


def load_latest(folder) -> dict | None:
    """The state of the newest checkpoint, or None if there is none."""
    paths = sorted(Path(folder).glob("step-*.pt"))
    if not paths:
        return None
    return torch.load(paths[-1], map_location="cpu", weights_only=True)
