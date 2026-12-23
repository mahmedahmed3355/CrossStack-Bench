# Trainer specification

This document is the reference for how a training run must behave. Everything runs on the CPU.

## Run

`python -m trainer --config <file> --out <dir>` trains one model and writes two files to `<dir>`:

- `model.pt`: the `state_dict` of the trained model.
- `metrics.jsonl`: one JSON object per optimizer update, in order:

| Field | Meaning |
| --- | --- |
| `update` | Number of the update, starting at 1 |
| `epoch` | Epoch of the update, starting at 0 |
| `lr` | Learning rate used by this update |
| `loss` | Mean loss over all samples of this update's window, before the update |

## Data and model

- The data is a CSV file with a header. The last column is the target.
- `torch.manual_seed(seed)` is called right before the model is built.
- Epoch `e` visits the samples in the order of `torch.randperm`, with a generator seeded with
  `seed + e`, cut into batches of `batch_size`. The last batch of an epoch may be smaller.
- The loss is the mean squared error. The optimizer is SGD with `lr`, `momentum` and
  `weight_decay` from the config.

## Gradient accumulation

A **window** is `accum_steps` consecutive batches of an epoch. There is one optimizer update per
window.

- Accumulation only saves memory. It does not change the result: an update is the same as one
  computed from a single batch that holds all samples of the window.
- So the gradient of an update is the gradient of the mean loss over all **samples** of the
  window. Every sample has the same weight, also when batches differ in size.
- A window never crosses epochs. When the number of batches is not a multiple of `accum_steps`,
  the batches left at the end of the epoch form a shorter window, which gets its own update.
- When `max_grad_norm` is set, the gradient of the whole window is clipped to that norm once,
  right before the update. `null` means no clipping.

## Learning rate

The rate depends only on the number of the update `u` (1 for the first one), never on the number
of batches. `T` is the total number of updates of the run and `W` is `warmup_updates`.

- `constant`: always `lr`.
- `warmup_cosine`:
  - for `u <= W`: `lr * u / W`, so the first update already has a rate above zero and update `W`
    uses the full `lr`;
  - for `u > W`: with `p = (u - W) / (T - W)`,
    `min_lr + (lr - min_lr) * (1 + cos(pi * p)) / 2`, so the last update uses `min_lr`;
  - `W` may be 0, and is always smaller than `T`.
