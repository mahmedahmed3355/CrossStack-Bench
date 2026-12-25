Our training job in `/app` runs on machines that can disappear at any time. It is supposed to survive that: a launcher
(`elastic/launch.py`) starts the workers, the workers (`elastic/train.py`) train together with DistributedDataParallel and save
checkpoints (`elastic/checkpoint.py`), and after a failure the job continues from the last one. In practice it does not work:

1. When a worker is killed while it saves, the job cannot start again, because the newest checkpoint is broken. Sometimes it also
   continues from a checkpoint that is not the newest.
2. A job that was interrupted gives another model than one that was not, and so does a job with another number of workers. The
   metrics have some steps twice.
3. When one worker dies, the job usually hangs forever. The same happens when a worker is stuck. And when we have fewer
   machines than before, it cannot continue at all.

Make it work as described in `docs/SPEC.md`. You may change these three files; leave `elastic/model.py`, `docs/` and `data/` alone.
There is no GPU and no network, everything runs with gloo on 127.0.0.1:

    python -m elastic.launch --workers 3 -- python -m elastic.train --data data/train.npz --out runs/demo
