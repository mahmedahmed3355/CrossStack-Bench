# evalx: specification

`python -m evalx run --world W --shards DIR --out DIR` evaluates the model of `evalx/model.py` on every
`*.jsonl` file in `--shards` with W processes (ranks) that talk over `torch.distributed` (`gloo`, CPU), and
writes `report.json` and `metrics.prom` to `--out`. Every number in both files is the same for every W from 1 up,
and the same however the shards are spread over the ranks.

## Input (`evalx/ingest.py`)

- The shards are the `*.jsonl` files of the directory, sorted by name. `list_shards(dir)` returns them;
  a shard's *index* is its position in that list.
- `assign(shards, rank, world)` returns the shards rank `rank` reads: those whose index `i` has
  `i % world == rank`, in order. Every shard is read by exactly one rank, also when there are fewer shards than
  ranks.
- A shard is UTF-8 text; its lines are separated by `\n` (the last one may or may not end with `\n`). A line
  that is empty or only whitespace is ignored. Every other line is either a record or *malformed*.
- `parse(line)` returns the record of a line, or `None` when it is malformed. A line is a record when it is a
  JSON object with:
  - `id`: a non-empty string;
  - `version`: an integer `>= 0`;
  - `features`: a list of exactly 4 numbers, all finite;
  - `label`: the integer `0` or `1`.

  JSON `true` and `false` are not numbers here, `"1"` is not an integer, and `NaN` or `Infinity` (which
  Python's `json` accepts) are not finite. Other fields are allowed and ignored. The record is
  `{"id", "version", "features": [4 floats], "label"}`.
- `read_shard(path, index)` returns `(records, malformed)`: the records of the shard in file order, each with
  `"pos": [index, n]` where `n` counts the lines of the file from 0 (ignored lines count too), and the number of
  malformed lines.

## Duplicates (`evalx/dedup.py`)

The same `id` can appear many times, in one shard or in several. Only one copy counts: the one with the highest
`version`; among copies with that version, the one with the greatest `pos` (the latest in shard order, then
line order). Malformed lines never count, whatever they hold.

`global_dedup(records)` is called by every rank of the group with the records it read, and returns
`(winners, duplicates)`: the winning copies among this rank's own records (so every winner is returned by
exactly one rank, the one that read it), and the number of valid lines that lost, over all ranks together.

## Metrics (`evalx/reduce.py`)

`global_metrics(scores, labels)` is called by every rank with `model.score(features)` and the label of each
of its winners, and returns the same dict on every rank, over the winners of all ranks:

| Key | Value |
|---|---|
| `records` | number of winners (n) |
| `positives` | winners with label 1 |
| `log_loss` | `math.fsum` of the losses divided by n; a loss is `-log(p)` for label 1 and `-log(1 - p)` for label 0, with `p` the score clamped to `[1e-12, 1 - 1e-12]` |
| `accuracy` | the share of winners where `score >= 0.5` is the same as `label == 1` |
| `auc` | over all (positive, negative) pairs: the share where the positive scores higher, ties counting one half |
| `quantiles` | `{"p50", "p90", "p99"}` of the scores, by nearest rank: with the scores sorted ascending, the q-quantile is the element at position `ceil(q * n)` counted from 1 |

With n = 0, `log_loss`, `accuracy` and every quantile are `null`; `auc` is `null` unless there is at least one
positive and one negative.

## Telemetry (`evalx/telemetry.py`)

`write(out, valid_lines, malformed_lines, scores)` is called by every rank with the numbers of valid and
malformed lines it read and the scores of its winners. Rank 0 writes `out/metrics.prom` (all at once: write to
another name in the same directory, then rename) in the Prometheus text format, every line ending in `\n`:

```
# HELP evalx_lines_total Input lines by rank and outcome.
# TYPE evalx_lines_total counter
evalx_lines_total{rank="0",outcome="valid"} <int>
evalx_lines_total{rank="0",outcome="malformed"} <int>
evalx_lines_total{rank="1",outcome="valid"} <int>
...                                   (both lines for every rank, in rank order)
# HELP evalx_records Unique records evaluated.
# TYPE evalx_records gauge
evalx_records <int>
# HELP evalx_score Scores of the unique records.
# TYPE evalx_score histogram
evalx_score_bucket{le="0.1"} <int>
...                                   (le = 0.1, 0.2, ..., 0.9, then +Inf)
evalx_score_bucket{le="+Inf"} <int>
evalx_score_sum <repr of the math.fsum of all scores>
evalx_score_count <int>
```

A bucket counts the scores **less than or equal to** its bound, over all ranks (so the counts never go down,
and `+Inf` counts every score).

## The job (`evalx/__main__.py`, `evalx/run.py`)

Every rank reads its shards, then the ranks remove the duplicates, compute the metrics and write the
telemetry together, and rank 0 writes `out/report.json` (all at once, like `metrics.prom`):

```
{"lines_valid": ..., "lines_malformed": ..., "duplicates": ..., "records": ..., "positives": ...,
 "log_loss": ..., "accuracy": ..., "auc": ..., "quantiles": {"p50": ..., "p90": ..., "p99": ...}}
```

A report must never describe less data than was asked for. If anything fails on any rank (a shard that cannot
be read, for example), the command exits with a non-zero status, every rank stops, and `out` holds no
`report.json`. Before it starts, a run removes `report.json` and `metrics.prom` left in `out` by an earlier run.
