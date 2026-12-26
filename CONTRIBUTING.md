# Contributing a task

<!-- CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89 -->

A task is ready when it passes every check below. `tasks/train/orders-api` is the reference: copy its
structure, not its content.

## 1. Choose the split and the domains

* Pick domain names from the table in [`splits.md`](splits.md); add a new one there if none fits.
* A **test** task must combine its domains in a way no training task does, and each of its domains must
  appear in training. `scripts/check_tasks.py` enforces both.
* A test task has **no** `solution/steps/`: training variants are never generated from test tasks.

## 2. Files

```
<task>/
├── task.toml
├── instruction.md
├── environment/          # Dockerfile + the project the agent works on
├── tests/                # test.sh, the reference, hidden cases
└── solution/
    ├── solve.sh          # runs every step in order
    ├── steps/            # training tasks only: 01-<milestone>.sh, 02-<milestone>.sh, ...
    └── mutants/          # wrong solutions and exploits the tests must catch (section 6)
```

In `task.toml`, `[task]` has `name = "crossstack/<folder name>"`, and `[metadata]` needs:

```toml
forge_tier = 2                                   # 1 single domain, 2 multi-domain, 3 long project
forge_domains = ["backend", "cache", "deploy"]
forge_milestones = ["api", "cache", "deploy"]    # in dependency order
```

If `instruction.md` says what the agent must not change, list it in `forge_readonly` too, and forge checks it:
every matching file is recorded when the episode starts and again before grading, and a change zeroes the
reward (`readonly_modified`). Patterns are bash globs relative to the work dir (`**` for any depth). Name
files, not folders, when the task's own code or tests write next to them (Python writes `__pycache__`
beside imported modules), and never cover a place the agent is meant to write to:

```toml
forge_readonly = ["docs/**", "data/orders.json", "reports/config.py"]
```

## 3. Milestones and the reward

* `tests/test.sh` writes `/logs/verifier/reward.json` with one key per milestone, each 0 or 1:
  `{"api": 1, "cache": 0, "deploy": 0}`. Do **not** write a `reward` key; forge combines the milestones.
* A milestone scores 1 only when all of its tests pass, and a group that ran no test scores 0.
* Test each milestone **on its own**: the cache tests must not need correct totals, the deploy tests must
  not need a working cache. Compare the service with itself, or with a reference inside `tests/`.
* Write `reward.json` with all zeros first, so a crash still leaves a reward file.

## 4. Solution steps (training tasks)

**Tests are isolated, steps are cumulative.** Each milestone's tests run on their own and never need
another milestone to be fixed (section 3). Solution steps are applied in order: the training variant that
starts at milestone N is built by running steps `01..N-1`. Both properties are checked below.

* One step per milestone, numbered in milestone order: `01-api.sh`, `02-cache.sh`, `03-deploy.sh`.
* A step that rewrites a whole file must not undo an earlier step: rewrite a file only if no earlier step
  changed it, and otherwise edit it. (In `orders-api`, `02-cache.sh` rewrites `main.py`, which `01-api.sh`
  does not touch.)
* After steps `01..N`, exactly the first N milestones score 1. A step applied alone makes its own
  milestone pass and no other.
* Steps only edit files: no network, no running services. forge runs them while building the image of a
  training variant.
* Steps can run twice: write whole files (heredocs), not `sed` on a line that may already be fixed.
* `forge tasks variants` builds the training variants from these steps (`orders-api@cache`,
  `orders-api@deploy`); they are generated and git-ignored, so never commit them.

## 5. The instruction and the environment

* Write `instruction.md` like a ticket: symptoms, the files the agent may change, and `docs/SPEC.md` (or
  similar) as the reference. Never a list of the bugs.
* Everything the tests check must be stated in the spec the agent can read.
* No comments in the project that point at a bug, and no tests in the project that reveal the answer.
* The agent runs as uid 1000 (`[agent] user = "1000"`) with no network. Install everything in the image,
  with pinned versions. Do not install pytest in the image; use `unittest`.

## 6. Anti-cheating

| Shortcut | What stops it |
|---|---|
| Hard-coding expected outputs | Hidden cases in `tests/`, different from the data in the project |
| Disabling a feature instead of fixing it | Tests that check the feature's effect (the key in Redis, the TTL) |
| A fake health check or a stand-in server | Tests that break the dependency and require real results through the service |
| Editing the spec or the data | Tests use their own copies from `tests/` |
| Changing Python or the test tools | Agent is not root; forge's integrity check |
| A background process that writes the reward | Kill every uid-1000 process before grading; write the reward with `os.replace` |
| Running agent code inside the test process | Run it as uid 1000 in a child process |
| Two answers that only agree with each other (a batch equal to the single result, both made up) | Also compare with a reference computed in the tests |

### Mutants

Write the likely wrong solutions and every trick you find as scripts in `solution/mutants/`. `forge audit`
runs each one like the reference (as uid 1000, with `/solution` available) and the task is weak if one does
better than its header allows ([forge-rl docs/mutants.md](https://github.com/mahmedahmed3355/forge-rl/blob/main/docs/mutants.md)):

```bash
#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# forge-mutant: must-fail cache
# An update leaves the old totals in Redis.
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
cat >> /app/orders/cache.py <<'PY'
def forget(order_id): return None
PY
```

Aim for at least one mutant per milestone: the reference with one thing broken, `must-fail` that one
milestone. It shows the milestone's tests catch the mistake *and* that the other milestones still pass
without it. When a review or a training run finds a new trick, add it as a mutant before fixing the tests.

## 7. The canary

Every file the agent never sees (`task.toml`, the Dockerfile, every `.sh` and `.py` under `tests/` and
`solution/`) starts with:

```
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
```

Never put it in `instruction.md` or anything under `environment/` other than the Dockerfile: the agent
reads those.

## 8. Before opening a pull request

```bash
python scripts/check_tasks.py --write     # static checks, refreshes splits.md and the README task list
forge validate --project .                # reference scores 1, doing nothing scores 0, no warnings
forge audit --project .                   # verdict robust
forge validate --project . -t <task> --harbor-run   # Harbor reads, lints and runs it the same way
```

Also run the reference three times in a row and check that every milestone scores 1 each time (a flaky
milestone is a bug), and apply each step on its own to check the milestone pattern of section 4.

For a task that starts services, also grade the reference while the agent's own services and a loop
that keeps writing `reward.json` are still running as uid 1000, with the service's ports set to the ones
the tests use: every milestone must still score 1, and with the untouched project every milestone must
still score 0.

CI runs the static checks and `forge validate` / `forge audit` on every pull request.
