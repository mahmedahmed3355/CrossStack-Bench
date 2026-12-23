#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone accumulation: one update per window, every sample with the same weight.
set -e

cat > /app/trainer/accumulate.py <<'EOF'
"""Gradient accumulation: several batches per optimizer update."""

import torch


class Accumulator:
    def __init__(self, model, optimizer, accum_steps: int, max_grad_norm: float | None):
        self.model = model
        self.optimizer = optimizer
        self.accum_steps = accum_steps
        self.max_grad_norm = max_grad_norm
        self.window_loss = 0.0  # mean loss over the samples of the last window
        self.optimizer.zero_grad()
        self._reset()

    def _reset(self) -> None:
        self._batches = 0
        self._samples = 0
        self._loss_sum = 0.0

    def step(self, loss: torch.Tensor, num_samples: int, last: bool) -> bool:
        """Take the mean loss of one batch. Return True if the weights were updated.

        `last` marks the last batch of an epoch.
        """
        # Sum over samples now, divide by the size of the window right before the update.
        (loss * num_samples).backward()
        self._batches += 1
        self._samples += num_samples
        self._loss_sum += loss.item() * num_samples

        updated = last or self._batches == self.accum_steps
        if updated:
            for parameter in self.model.parameters():
                parameter.grad /= self._samples
            if self.max_grad_norm is not None:
                torch.nn.utils.clip_grad_norm_(self.model.parameters(), self.max_grad_norm)
            self.optimizer.step()
            self.optimizer.zero_grad()
            self.window_loss = self._loss_sum / self._samples
            self._reset()
        return updated
EOF
