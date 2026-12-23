#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone schedule: count updates instead of batches, warmup from 1, cosine after the warmup.
set -e

cat > /app/trainer/schedule.py <<'EOF'
"""Learning rate schedules, as a function of the number of finished updates."""

import math

from torch.optim.lr_scheduler import LambdaLR


def build_scheduler(optimizer, config, total_updates: int) -> LambdaLR:
    warmup = config.warmup_updates
    floor = config.min_lr / config.lr

    def constant(step: int) -> float:
        return 1.0

    def warmup_cosine(step: int) -> float:
        update = step + 1
        if update <= warmup:
            return update / warmup
        progress = min(1.0, (update - warmup) / (total_updates - warmup))
        return floor + (1 - floor) * 0.5 * (1 + math.cos(math.pi * progress))

    schedules = {"constant": constant, "warmup_cosine": warmup_cosine}
    return LambdaLR(optimizer, schedules[config.schedule])
EOF

cat > /app/trainer/loop.py <<'EOF'
"""The training loop."""

import json
import math
from pathlib import Path

import torch
from torch.nn.functional import mse_loss

from trainer.accumulate import Accumulator
from trainer.data import epoch_batches, load_data
from trainer.model import build_model
from trainer.schedule import build_scheduler


def train(config, out_dir: str) -> list[dict]:
    """Train a model, write metrics.jsonl and model.pt to `out_dir`, return the metrics."""
    inputs, targets = load_data(config.data)
    torch.manual_seed(config.seed)
    model = build_model(inputs.shape[1], config.hidden)
    optimizer = torch.optim.SGD(
        model.parameters(),
        lr=config.lr,
        momentum=config.momentum,
        weight_decay=config.weight_decay,
    )

    batches_per_epoch = math.ceil(len(inputs) / config.batch_size)
    updates_per_epoch = math.ceil(batches_per_epoch / config.accum_steps)
    scheduler = build_scheduler(optimizer, config, config.epochs * updates_per_epoch)
    accumulator = Accumulator(model, optimizer, config.accum_steps, config.max_grad_norm)

    records = []
    for epoch in range(config.epochs):
        batches = epoch_batches(inputs, targets, config.batch_size, config.seed, epoch)
        for index, (x, y) in enumerate(batches):
            loss = mse_loss(model(x), y)
            updated = accumulator.step(loss, len(x), last=index == len(batches) - 1)
            if updated:
                records.append({
                    "update": len(records) + 1,
                    "epoch": epoch,
                    "lr": scheduler.get_last_lr()[0],
                    "loss": accumulator.window_loss,
                })
                scheduler.step()

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "metrics.jsonl", "w") as f:
        for record in records:
            f.write(json.dumps(record) + "\n")
    torch.save(model.state_dict(), out / "model.pt")
    return records
EOF
