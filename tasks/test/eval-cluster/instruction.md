`python -m evalx run` in `/app` evaluates our scoring model over the sharded data in `data/shards` with several
processes, and nobody trusts its numbers: they change with the number of processes, the log loss is `NaN`, and
last week it reported happily on a fraction of the data after a shard could not be read.

Make the whole job match `docs/SPEC.md`: which lines count, which copy of a repeated record counts, the metrics
over all processes, the `metrics.prom` file, and how a run fails. The document says what every function in
`evalx/` must do; the checks call those functions from other programs, with up to 4 processes, as well as the
command itself.

Do not change `evalx/model.py`, `docs/` or the data.
