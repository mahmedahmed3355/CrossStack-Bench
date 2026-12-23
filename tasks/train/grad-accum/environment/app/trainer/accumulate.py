"""Gradient accumulation: several batches per optimizer update."""

import torch


class Accumulator:
    def __init__(self, model, optimizer, accum_steps: int, max_grad_norm: float | None):
        self.model = model
        self.optimizer = optimizer
        self.accum_steps = accum_steps
        self.max_grad_norm = max_grad_norm
        self.window_loss = 0.0  # mean loss over the samples of the last window
        self._reset()

    def _reset(self) -> None:
        self._batches = 0
        self._samples = 0
        self._loss_sum = 0.0

    def step(self, loss: torch.Tensor, num_samples: int, last: bool) -> bool:
        """Take the mean loss of one batch. Return True if the weights were updated.

        `last` marks the last batch of an epoch.
        """
        self.optimizer.zero_grad()
        loss.backward()
        self._batches += 1
        self._samples += num_samples
        self._loss_sum += loss.item() * num_samples

        updated = self._batches == self.accum_steps
        if updated:
            if self.max_grad_norm is not None:
                torch.nn.utils.clip_grad_norm_(self.model.parameters(), self.max_grad_norm)
            self.optimizer.step()
            self.window_loss = self._loss_sum / self._samples
        if updated or last:
            self._reset()
        return updated
