# Registry

Versions of models on disk, under `<DATA_DIR>/registry`. Several processes use it at the same time:
workers, the API and people with the command line.

## Layout

```
registry/models/<name>/
├── production.json            {"version": 3, "history": [1, 2]}
└── versions/
    ├── 1/model.pt
    ├── 1/manifest.json
    └── 2/...
```

`manifest.json` holds `name`, `version`, `created_at` (Unix time), `sha256` and `size` of `model.pt`, and
`metrics` (the content of the metrics file, `{}` without one). `production.json` exists once a version was
promoted; `history` lists the versions that were in production before, oldest first.

You may add other files next to `versions/` if you need them. Readers of this layout must keep working,
also on a registry that has only the files above.

## Rules

- A directory in `versions/` without a `manifest.json` is not a version: it is what an interrupted publish
  leaves behind. It is ignored everywhere, and it must not get in the way of later publishes.
- A version becomes visible in one step. Nobody may ever see a manifest whose `model.pt` is missing,
  incomplete or different. The same holds for `production.json`: readers see the old or the new content.
- Version numbers start at 1 and always grow. A number is never used twice, also not after the version was
  deleted.
- Any number of processes may publish the same model at the same time. All of them succeed, with different
  versions.

## Command line

`python -m foundry.registry <command>` prints one JSON value to stdout. Errors go to stderr and leave the
registry unchanged.

| Command | Result |
| --- | --- |
| `publish NAME --model FILE [--metrics FILE]` | `{"name", "version"}` |
| `list NAME` | a list of `{"version", "created_at", "val_loss", "production"}`, oldest first |
| `promote NAME VERSION [--force]` | `{"name", "version"}` |
| `rollback NAME` | `{"name", "version"}` with the version now in production |
| `delete NAME VERSION` | `{"name", "version"}` |
| `gc NAME --keep K` | `{"deleted": [...]}`, in ascending order |
| `verify NAME` | `{"ok": [...], "corrupt": [...]}`, in ascending order |

- **promote** first checks the file against `sha256`. If there is a production version, the new one must
  not be worse: its `val_loss` must be a number and not higher than the one in production. (A production
  version without a `val_loss` accepts any number.) `--force` skips this comparison, but never the check of
  the file. Promoting the version that is already in production changes nothing.
- **rollback** goes back to the newest version in `history` that still exists, and removes it and everything
  after it from `history`. The version that was in production does not go into `history`, so repeated
  rollbacks go further back. The file is checked like in `promote`.
- **delete** refuses to delete the production version.
- **gc** deletes all versions except the newest `K` (`K` is at least 1), the one in production and the one
  that `rollback` would go back to.

| Exit code | Meaning |
| --- | --- |
| 0 | Done |
| 2 | Wrong usage, or an invalid model name |
| 3 | Refused: worse than production, nothing to roll back to, or deleting the production version |
| 4 | The model, the version or an input file does not exist |
| 5 | The file does not match its `sha256`; also `verify` when anything is corrupt |

`list`, `verify` and `gc` of a model without any version are exit code 4.
