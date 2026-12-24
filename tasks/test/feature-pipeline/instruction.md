The churn model in `/app` had a validation AUC of 0.99 when we trained it. In production it is about 0.6. The model itself
(`churn/model.py`) is fine; we think something is wrong with the data on its way to the model. Make the pipeline match `docs/SPEC.md`.

What we noticed so far:

1. The feature table says things about users that nobody could know at that time, and some users have more logins and payments
   in it than they really had.
2. With `num_workers=2` an epoch takes twice as many batches. Two runs with the same seed see the data in another order, and a
   run that continues in the middle of an epoch sees the wrong batches.
3. The validation AUC does not tell us anything about next month, and it changes from run to run with the same seed.

You may change `features.py`, `loader.py` and `training.py` in /app/churn. Do not change the other files, `docs/` or `data/`.

    python -m churn.features --data data --out runs/table
    python -m churn.training --table runs/table --out runs/model --seed 1

Do not aim for a high AUC. An honest one is much lower than 0.99.
