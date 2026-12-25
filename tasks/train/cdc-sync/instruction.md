`python -m cdc sync` in `/app` copies the changes of our user database into a SQLite replica from a stream that
delivers every change at least once, sometimes late. The replica drifts from the source. Make it match
`docs/SPEC.md`:

1. **Ordering.** Duplicate and late changes overwrite newer data, and the counts in `stats` are wrong.
2. **Deletes.** Deleted users come back when an old update arrives late, and compaction forgets deletes it
   should keep.
3. **Checkpoints.** After the process is killed and restarted, `stats` counts some changes twice.

`store.py`, `stream.py`, `__main__.py`, `docs/` and the data stay as they are. Keep the functions of the
document: the checks call them from other programs, and kill the sync at every point they can.
