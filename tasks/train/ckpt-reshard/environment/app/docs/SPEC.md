# shardtrain: specification

`python -m shardtrain --world W --steps S --ckpt DIR [--every K] [--seed N] [--resume]` trains a small model
with W processes (ranks) that talk over `torch.distributed` with the `gloo` backend, on the CPU. The settings
are in `shardtrain/config.py`; `model.py` and `data.py` are fixed.

## Training

- One *update* uses the `GLOBAL_BATCH` samples of `data.step_indices(seed, i)`, where `i` counts the updates
  of the whole run from 0, also across restarts. Rank `r` computes `data.rank_indices(indices, r, W)`; the
  loss is the sum of squared errors of its samples divided by `GLOBAL_BATCH`, and the gradients are summed
  over the ranks. So every world size trains the same model, up to rounding.
- The optimizer is Adam (`LR`, `BETAS`, `EPS`, bias correction with the number of updates done, counting the
  current one), sharded like ZeRO stage 1: every rank keeps `exp_avg` and `exp_avg_sq` for its own slice of the
  flat parameters (`model.get_flat`) and updates only that slice; then every rank has the full new parameters.
- `zero.shard_bounds(numel, W)` gives the slices `[start, end)`, in rank order, without gaps: every slice has
  `numel // W` elements, and the first `numel % W` ranks have one more.
- At the end, rank 0 writes `DIR/final.pt`: `{"step": S, "params": <flat parameters after S updates>}`.

## Checkpoints

A run saves a checkpoint after every update whose number (counted from 1) is a multiple of K, and after the
last one (S). The checkpoint after N updates is the directory `DIR/step-<N, 8 digits>/` with:

| File | Written by | Holds |
|---|---|---|
| `shard-<r>-of-<W>.pt` | rank r | `{"start", "end", "exp_avg", "exp_avg_sq"}`: its slice and Adam's two tensors for it |
| `params.pt` | rank 0 | the flat parameters after N updates |
| `meta.json` | rank 0 | `{"step": N, "world_size": W, "numel": ..., "bounds": [[start, end] of every rank, in rank order], "adam_step": N}` |

- `checkpoint.save(root, N, params, state)` is called by every rank of the group with `state` from
  `ShardedAdam.state()`, and returns the directory.
- A checkpoint **exists only once its `meta.json` exists**, and `meta.json` is written last: only after every
  rank has written its files. A file is never visible under its final name before it is complete (write to
  another name in the same directory, then rename), so a crash at any moment leaves either no file or a
  complete one. If a rank fails in the middle of a save, that checkpoint never gets a `meta.json`.
- `checkpoint.latest(root)` returns the directory of the checkpoint with the most updates that exists in that
  sense, or `None`; directories without `meta.json` do not count, whatever their name.

## Resuming and resharding

- With `--resume`, a run starts from `checkpoint.latest(DIR)` if there is one (otherwise from the start, like
  without `--resume`) and continues with update N + 1 as if it had never stopped: the same samples, the same
  Adam state and bias correction. With the same W, the final parameters are bit for bit those of a run that was
  never interrupted.
- The world size may change between runs. `checkpoint.load(path, rank, world)` returns `(N, params, state)`
  for rank `rank` of a job with `world` ranks: `state` is what `ShardedAdam.state()` of that rank would hold,
  for the slice `zero.shard_bounds(numel, world)[rank]`, built from the saved shards. The saved slices are the
  `bounds` in `meta.json`; do not assume they follow `shard_bounds` (older versions split differently).
  `load` reads files only; it needs no process group.
