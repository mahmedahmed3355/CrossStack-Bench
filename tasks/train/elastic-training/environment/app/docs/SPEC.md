# Elastic training

`elastic.launch` starts the workers of a job, each one a process with `elastic.train`. The workers train one model together with
DistributedDataParallel over gloo and save checkpoints. Our machines are cheap and disappear at any time, so workers die, hang, and
come back in another number. **The result must be the same as if nothing had happened.**

## Checkpoints (`elastic/checkpoint.py`)

`save(folder, state, keep=3)` writes `<folder>/step-<n>.pt` with `n = state["step"]` (made with `torch.save`, no zeros in front of the
number) and creates the folder if needed. `load_latest(folder)` returns the state of the newest checkpoint, or `None`.

- Whatever happens during `save` (the process is killed, the disk is full, the power fails), a file named `step-<n>.pt` is always
  complete, and the checkpoints from before are still there. So the data must be on the disk (`fsync`) before the file gets its name, and
  old checkpoints are only deleted after that.
- "Newest" is the highest step, as a number.
- `load_latest` skips checkpoints that cannot be read (empty or cut off, from a broken disk) and takes the newest one that can.
- After `save` of step `n` the folder has the newest `keep` checkpoints up to `n`, and nothing else: checkpoints with a higher step are
  damaged or from a history that we went back from, and files left over from a `save` that was killed are of no use.

## Training (`elastic/train.py`)

Let `N` be the number of rows, `B` the `--batch-size`, `W` the number of workers. The job has `S = ceil(N / B)` steps per epoch and
`epochs * S` steps in total, counted from 0. **All of the following is independent of `W`.**

- The order of the rows in epoch `e` is `numpy.random.default_rng([seed, e]).permutation(N)`. Its first `B` rows are the batch of the first
  step, and so on. The last batch of an epoch can be smaller; nothing is left out or repeated.
- `B` is the size of the batch of *all* workers together: worker `r` takes `batch[r::W]`. These parts can have different sizes, and a
  worker can even get no row at all.
- The loss of a step is the mean of the squared errors over the whole batch, and the update uses the gradient of exactly this loss.
- The optimizer is AdamW with `--lr` and a weight decay of 0.01. Step `s` uses `learning_rate(s, total, lr)`.
- The weights start as those of `DemandModel` right after `torch.manual_seed(seed)`.

Files in `--out`. Only the worker with rank 0 writes them; the other workers write nothing.

| File | |
| --- | --- |
| `checkpoints/` | A checkpoint after every `--save-every` steps and one after the last step, written with `save`. The state has `step` (number of finished steps), `model` (`state_dict` of `DemandModel`, without `module.`) and `optimizer` (`state_dict` of the optimizer) |
| `metrics.jsonl` | One line `{"step": s, "loss": x}` for every step, in order. `loss` is the loss of the whole batch, before the update. The lines of all steps before a checkpoint are in the file before the checkpoint is |
| `model.pt` | `state_dict` of `DemandModel` at the end |

When the job starts and there is a checkpoint with step `n`, it continues with step `n`, also in the middle of an epoch, and also if
the checkpoint was made with another number of workers. `metrics.jsonl` can then have lines of step `n` and later, and the last line can
be cut off. In the end every step is there exactly once. When all steps are done already, the job only writes `model.pt` again and ends with 0.

A worker touches `HEARTBEAT_FILE` when it starts and after every step.

## Launcher (`elastic/launch.py`)

`python -m elastic.launch [options] -- <command of a worker>` works with any command, not only with our training.

| Option | |
| --- | --- |
| `--workers N` | number of workers |
| `--slots-file F`, `--min-workers M` | see "Number of workers" |
| `--max-restarts R` | how often the job may be restarted |
| `--start-timeout`, `--heartbeat-timeout` | see "Failures", in seconds |
| `--grace` | seconds between SIGTERM and SIGKILL |

The workers that run together are a *round*. Every worker gets `RANK` (0, 1, ... without gaps), `WORLD_SIZE` (workers of this round),
`MASTER_ADDR` (127.0.0.1), `MASTER_PORT` (the same for the whole round, and free when the round starts), `RESTART_COUNT` (0 in the first
round, then 1, ...) and `HEARTBEAT_FILE` (one per worker, does not exist yet when the worker starts).

**Failures.** A round fails as soon as any worker

- ends with something else than 0, or is killed, no matter which rank it has and what the others do;
- has not touched its `HEARTBEAT_FILE` within `--start-timeout` after its start;
- has touched it, but not again for `--heartbeat-timeout`.

A worker that has ended with 0 is done and needs no heartbeat. When all have ended with 0, the launcher ends with 0.

**Restart.** The workers of a broken round cannot go on without the lost one, so all of them are stopped: SIGTERM to every worker, and
SIGKILL to what is still there after `--grace`. This includes the processes that a worker has started (they stay in its process group), and
also those of workers that have ended. Only when no process of the round is left, the next round starts. After `R` restarts the next failure is final: the
launcher stops the round and ends with 1. The launcher never leaves a process behind.

**Number of workers.** Without `--slots-file` every round has `N` workers. With it, the file has one number, the slots that we have
right now, and it is read again before every round. The round has `N` workers or as many as there are slots, whichever is less. With fewer
than `M` slots the launcher waits until there are enough; waiting is not a restart. A running round is left alone when the number changes.

**SIGTERM** to the launcher stops the workers in the same way, also while it waits, and it ends with 143.
