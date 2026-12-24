# Churn pipeline

Three steps: `python -m churn.features` turns the event log into a feature table, `churn.loader` reads the table in shuffled
batches, and `python -m churn.training` trains and validates the model. The model answers in production at any moment, with what
is known at that moment. Training must see the same.

## Event log

`data/events/<day>.jsonl` has one JSON object per line, in no particular order:

| Field | |
| --- | --- |
| `event_id` | id of the event |
| `user`, `type` | `type` is `login`, `payment`, `payment_failed`, `ticket` or `account_closed` |
| `time` | when it happened (seconds since 1970, UTC) |
| `received` | when it reached us, always later than `time`. Usually seconds, sometimes days. The files are split by this day |
| `amount` | cents, for the two payment types |

An event can be delivered several times: the copies have the same `event_id` and only differ in `received`. It is one event, and we
know it from its first delivery on.

`data/labels.csv` has `user`, `time` and `churned`: whether the user left in the days after `time`.

## Features

The features of a label with the time `t` use the events of its user that **we knew before `t`** (first `received` < `t`), and nothing
else. When an event happened is its `time`, also if it was received much later. "In `n` days" means `t - n * 86400 <= time < t`.

| Feature | |
| --- | --- |
| `logins_7d`, `logins_30d` | logins in 7 and in 30 days |
| `active_days_30d` | number of different days (UTC) with a login in 30 days |
| `days_since_login` | days since the last login, as a fraction (`seconds / 86400`); 30 if there is none in 30 days |
| `payments_30d`, `paid_30d` | number of `payment` events in 30 days, and their sum in whole currency units (`cents / 100`) |
| `failed_payments_30d`, `tickets_30d`, `closures_30d` | number of `payment_failed`, `ticket` and `account_closed` events in 30 days |

The table is a folder with `shard-0000.npz`, `shard-0001.npz` and so on (see `churn/table.py`). Each has the arrays `id` (line of the
label in `labels.csv`, from 0), `time`, `x` (the features in the order above, float32) and `y`. Rows are in the order of `id`.

## Loader

`make_loader(folder, batch_size, seed, epoch=0, num_workers=0, start_batch=0)` returns an iterable of batches: dictionaries with the
tensors `id`, `x` and `y`. It works on any table; shards can have different sizes.

- An epoch has every row exactly once. All batches have `batch_size` rows, only the last one can have fewer.
- The order is shuffled, both the shards and the rows inside each shard (more mixing is fine), and another one in every epoch. It depends on nothing but the table, `batch_size`, `seed` and `epoch`: not on
  `num_workers`, and not on the state of any global random generator.
- `start_batch=n` leaves out the first `n` batches of the epoch and continues with exactly the batches that would have come next.

## Training

`python -m churn.training --table <folder> --out <folder> [--seed N] [--epochs N]`

- **Split by time.** Order all `n` rows by `time`; the time of the row at position `n - int(n * 0.2)` (from 0) is the cut. Rows before the
  cut are for training, rows at or after it for validation. So every validation row is later than all training rows.
- Features are normalized with the mean and the standard deviation (divided by `n`, like `numpy.std`) of the **training rows**. A
  standard deviation of 0 is replaced by 1.
- Nothing about the validation rows may influence the model.
- The same table and seed give the same model, to the last bit.

It writes to `--out`:

| File | |
| --- | --- |
| `model.pt` | dictionary with `state_dict` of `ChurnModel`, `mean` and `std` |
| `val_scores.csv` | `id` and `score` (the probability of churn, as computed) of every validation row |
| `metrics.json` | `train_rows`, `val_rows`, and `auc`: the area under the ROC curve of these scores. Equal scores count half |
