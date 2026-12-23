The trainer in `/app` has two open tickets. Fix them so it matches `docs/SPEC.md`.

1. `configs/base.json` (batches of 8, accumulated 4 at a time) should train exactly like
   `configs/large_batch.json` (batches of 32), but the two runs end with different losses and
   weights, and the base run makes fewer updates.
2. With `configs/cosine.json` the warmup is over after two updates, and the learning rate
   reaches the minimum a quarter of the way through the run. With `accum_steps` set to 1, the
   very first update changes nothing and the rate jumps when the warmup ends.

You may change `accumulate.py`, `loop.py` and `schedule.py` in /app/trainer. Do not change the
other files. A run is started like this, on the CPU:

    python -m trainer --config configs/base.json --out runs/base
