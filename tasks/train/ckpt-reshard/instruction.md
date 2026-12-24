The training job in `/app` (`python -m shardtrain`) runs on several processes with a sharded Adam optimizer and
sharded checkpoints, and its checkpoints cannot be trusted. Make it match `docs/SPEC.md`.

1. **Save.** After a crash we found checkpoints that looked complete but were missing a shard or had a cut-off
   file, and the job resumed from them.
2. **Resume.** A job that is stopped and resumed ends with other weights than one that ran straight through,
   even with the same number of processes.
3. **Reshard.** We want to continue a job on a different number of processes, and that fails.

`config.py`, `model.py` and `data.py` stay as they are, and so does `docs/`. Keep the functions and the command
line of the document: the checks call them from other programs, with up to 4 processes.
