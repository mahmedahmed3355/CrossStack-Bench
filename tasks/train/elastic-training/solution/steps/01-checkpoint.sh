#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
set -e
cat > /app/elastic/checkpoint.py <<'EOF'
"""Checkpoints on disk: <folder>/step-<n>.pt. See docs/SPEC.md."""

import os
import re
import sys
from pathlib import Path

import torch


def checkpoints(folder) -> dict[int, Path]:
    """Path of every checkpoint by step, the newest first."""
    found = {}
    for path in Path(folder).glob("step-*.pt"):
        if match := re.fullmatch(r"step-(\d+)\.pt", path.name):
            found[int(match[1])] = path
    return dict(sorted(found.items(), reverse=True))


def sync_folder(folder: Path) -> None:
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(folder, state: dict, keep: int = 3) -> None:
    """Writes state as the checkpoint of state["step"] and keeps the newest `keep` checkpoints up to it."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    step = state["step"]
    # The name only appears once the data is on the disk. Until then all old checkpoints stay.
    unfinished = folder / "unfinished.tmp"
    with open(unfinished, "wb") as f:
        torch.save(state, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(unfinished, folder / f"step-{step}.pt")
    sync_folder(folder)

    keepers = [path for number, path in checkpoints(folder).items() if number <= step][:keep]
    for path in folder.iterdir():
        if path not in keepers:
            path.unlink()


def load_latest(folder) -> dict | None:
    """The state of the newest checkpoint that can be read, or None if there is none."""
    for path in checkpoints(folder).values():
        try:
            return torch.load(path, map_location="cpu", weights_only=True)
        except Exception as error:  # torch raises many types for damaged files
            print(f"skipping {path}: {type(error).__name__}", file=sys.stderr)
    return None
EOF
