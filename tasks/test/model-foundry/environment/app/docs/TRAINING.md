# Training

`python -m foundry.training --config <file> --out <dir> [--resume] [--max-updates N]`

Runs are deterministic: the same config gives the same numbers every time. `configs/churn.json` is an
example config.

## Data

- A CSV file with a header; the last column is the 0/1 target, the others are the features.
- The last `int(rows * val_fraction)` rows are the validation set, the rest is the training set.
- Features are standardized with the mean and the (unbiased) standard deviation of the **training rows
  only**. The validation rows must not influence them.

## Updates

- `torch.manual_seed(seed)` right before the model is built; dropout draws from the same generator.
  Nothing else may draw from it.
- Epoch `e` visits the training rows in the order of `epoch_order(rows, seed, e)`, in batches of
  `batch_size`. The last batch may be smaller.
- The loss is the binary cross entropy on logits. The optimizer is AdamW with `lr` and
  `weight_decay`. Weight decay applies to weight matrices only, **not to biases**.
- The learning rate falls linearly: update `u`, counted from 0, uses `lr * (1 - u / U)`, where `U` is the
  number of updates of the whole run.
- An exponential moving average (EMA) of the weights starts at the initial weights. **After** every
  update it becomes `ema_decay * ema + (1 - ema_decay) * weights`, with the weights the update produced.

## Validation

At the end of every epoch the model is evaluated on the validation set with the **EMA weights**, in
evaluation mode. Evaluating must not change the training run in any way.

- `val_loss` is the mean loss, `val_auc` the area under the ROC curve. For `val_auc` the logits are rounded to 4
  decimals, and a positive and a negative row with the same score count as half a correct pair.
- The best epoch is the one with the lowest `val_loss`, the first one if several are equal.

## Output

- `metrics.json`: `epochs` (a list with `epoch`, `train_loss`, `val_loss` and `val_auc`), `best_epoch`, and
  the `val_loss` and `val_auc` of the best epoch. `train_loss` is the mean of the losses the updates of the
  epoch saw, weighted by the batch sizes.
- `model.pt`: a dictionary with `state_dict` (the EMA weights **as they were at the best epoch**), `mean`,
  `std` and `features` (the names, in the order of the columns).

Both exist only after a complete run.

## Checkpoints and resuming

- After every `checkpoint_every` updates of the run a checkpoint is written to
  `<out>/checkpoints/update-<number>.pt`. The newest 3 are kept.
- A checkpoint appears under its final name only when it is complete.
- A run can die at any moment (`kill -9`). The same command with `--resume` continues from the newest
  checkpoint and must end with **exactly** the same `metrics.json` and `model.pt` as a run that never
  stopped, wherever in an epoch it died, and however often.
- A checkpoint that cannot be read (for example cut off by a full disk) is skipped, and the next older one
  is used.
- `--resume` without a usable checkpoint starts from the beginning. A run without `--resume` always starts
  from the beginning and removes the checkpoints in `<out>`.
- `--max-updates N` stops right after update `N` of the run with exit code 75, like a crash would: without
  writing anything else. It exists for testing.
