# Exports

`python -m ledger.export run --from 2026-03-01 --to 2026-03-31` writes the payments of every day from the first to the last
(both included) to files, and prints `{"written": [...], "unchanged": [...]}` with the days.

## Days

A day begins and ends at midnight in `EXPORT_TIMEZONE`. Because of daylight saving time a day can have 23 or 25 hours, and in
some zones midnight does not exist on some days; the day then begins at its first moment. A payment belongs to exactly one
day.

## Files

```
<DATA_DIR>/exports/day=2026-03-01/_manifest.json
<DATA_DIR>/exports/day=2026-03-01/<any name>.jsonl.gz
```

A file has one JSON object per line, compressed with gzip:

```json
{"id": "p1", "account": {"id": "a7", "name": "Mona", "country": "EG"}, "merchant": "Nile Books", "currency": "KWD",
 "amount": "1.250", "status": "settled", "created_at": "2026-03-01T08:00:00.250Z"}
```

- Payments are ordered by `created_at` and then `id`, through all files of the day in the order of the manifest. Every file
  has `EXPORT_ROWS_PER_FILE` rows, only the last one can have fewer. A day without payments has no files.
- `account` is `null` when the replica has no such account.
- `created_at` is in UTC, always with three decimals and a `Z`.

`_manifest.json`:

```json
{"day": "2026-03-01", "timezone": "Africa/Cairo", "start": 1772316000000, "end": 1772402400000, "rows": 2,
 "totals": {"KWD": "2.500"}, "files": [{"name": "...", "rows": 2, "sha256": "..."}]}
```

`start` (included) and `end` (not included) are the limits of the day in milliseconds. `totals` has the sum for every currency
of the day.

## Rules

- **One moment.** All of a day (payments, accounts, totals) comes from one state of the replica, although others write to it at
  the same time.
- **Safe to read.** Whoever reads the manifest finds every file in it, complete and with the right hash, at any moment: while an
  export runs, after one was killed, and also when the manifest was replaced a moment ago. So the files of the manifest
  before the current one stay, and are removed when the day is written once more. Files that belong to neither of the two
  are removed when the day is written.
- **Nothing to do, nothing done.** If the content of a day is what the manifest already describes, and its files are intact, the
  day is `unchanged`: no file in its folder is touched. Otherwise it is `written`.
- The same content always gives the same bytes.

## Checking

`python -m ledger.export verify --from ... --to ...` compares the files with the manifests (not with the replica) and prints
`{"ok": [...], "damaged": [...], "missing": [...]}`. A day is `missing` without a manifest, and `damaged` when a file is
missing or has the wrong hash, or when the rows or totals do not add up.

Exit codes: 0 done, 2 wrong usage (also `--from` after `--to`), 4 there is no replica (only `run`), 5 `verify` found something
damaged or missing.
