# CrossStack-Bench

Long-horizon engineering tasks for terminal agents where one problem crosses several layers of a
system (GPU code, training, backend services, caches, containers, Kubernetes), with partial credit per
milestone and a train/test split built to measure **compositional generalization**: can an agent that
learned the parts on their own solve a combination it never saw?

> **Status: early (v0.1, in progress).** Tasks are being added (the list below). There are no model
> results yet; every number this README will report will come from runs anyone can reproduce.

## Tasks

<!-- tasks:start -->
20 tasks (14 train, 6 dev), 81 milestones, 416 mutants. CI requires `forge audit` to call every task robust, which includes catching every mutant.

| Task | Split | Tier | Domains | Milestones | Mutants | What it is |
|---|---|---|---|---|---|---|
| [`cdc-sync`](tasks/train/cdc-sync) | train | 1 | data | ordering, deletes, checkpoint | 15 | Fix a change-data-capture replica: LSN ordering with duplicates and late events, tombstones and compaction, and exactly-once batches across crashes. |
| [`grad-accum`](tasks/train/grad-accum) | train | 1 | pytorch | accumulation, schedule | 4 | Fix gradient accumulation and the learning rate schedule in a small PyTorch training loop. |
| [`metrics-exporter`](tasks/train/metrics-exporter) | train | 1 | observability | format, histogram, threads | 17 | Fix a small Prometheus metrics library: the text format, histogram buckets and thread safety. |
| [`report-cache`](tasks/train/report-cache) | train | 1 | cache | keys, stampede, invalidation | 17 | Fix the Redis cache in front of slow sales reports: keys, cache stampede and invalidation. |
| [`service-launcher`](tasks/train/service-launcher) | train | 1 | deploy | readiness, shutdown, supervision | 20 | Fix the scripts that start, stop and supervise a small HTTP service. |
| [`webapp-rollout`](tasks/train/webapp-rollout) | train | 1 | kubernetes | replicas, rollout, status | 18 | Fix a small Kubernetes controller that keeps the pods of a web app running and rolls out new versions. |
| [`ckpt-reshard`](tasks/train/ckpt-reshard) | train | 2 | distributed, pytorch | save, resume, reshard | 12 | Fix sharded checkpoints of a multi-process PyTorch job: atomic saves, exact resume and resharding to another world size. |
| [`elastic-training`](tasks/train/elastic-training) | train | 2 | distributed | checkpoint, resume, recovery | 33 | Make a distributed PyTorch training job survive dying and hanging workers, with the same result as without failures. |
| [`idempotent-api`](tasks/train/idempotent-api) | train | 2 | backend | idempotency, pagination, conditional | 31 | Make a FastAPI payments service safe for retries, paging and concurrent edits, also with several server processes. |
| [`orders-api`](tasks/train/orders-api) | train | 2 | backend, cache, deploy | api, cache, deploy | 6 | Fix wrong order totals, a stale Redis cache and a broken service launch in a FastAPI app. |
| [`edge-gateway`](tasks/train/edge-gateway) | train | 3 | backend, cache, observability | routing, caching, coalescing, ratelimit, telemetry | 30 | Take over an HTTP gateway: routing and forwarding headers, an HTTP cache with Vary and revalidation, request coalescing, per-client rate limits and Prometheus metrics, all thread-safe. |
| [`fused-xent`](tasks/train/fused-xent) | train | 3 | cuda, pytorch | build, forward, backward, dtype, determinism, perf, integration | 31 | Repair a fused softmax + cross-entropy CUDA operator for PyTorch across the whole stack (build, kernels, autograd, dtypes, determinism, speed) and put it in a training loop. |
| [`job-queue`](tasks/train/job-queue) | train | 3 | backend, cache, data, deploy | store, queue, dedup, cache, lifecycle, api | 19 | Take over a durable job queue: a crash-safe store, claim/lease delivery, idempotent enqueue, a status cache, worker shutdown and an HTTP API, until all of it matches its documents. |
| [`payment-stream`](tasks/train/payment-stream) | train | 3 | backend, data, observability | log, replica, windows, export, api, telemetry | 25 | Take over a payment data platform: log, CDC replica, event-time windows, daily export, API and telemetry, until all of it matches its documents. |
| [`feature-pipeline`](tasks/test/feature-pipeline) | dev | 2 | data, pytorch | features, loader, training | 24 | Find out why a churn model is much worse in production: leaking features, a broken shard loader and a wrong evaluation. |
| [`model-serving`](tasks/test/model-serving) | dev | 2 | backend, pytorch | inference, batching, api | 7 | Fix wrong predictions, broken batching and a fragile API in a FastAPI service around a PyTorch model. |
| [`order-views`](tasks/test/order-views) | dev | 2 | cache, data, observability | aggregate, cache, tokens, service | 21 | Fix a live materialized view with a read cache: out-of-order changes, invalidation races, read-your-writes tokens and metrics. |
| [`eval-cluster`](tasks/test/eval-cluster) | dev | 3 | data, distributed, observability | ingest, dedup, reduce, telemetry, job | 23 | Take over a distributed evaluation job: strict input parsing, global deduplication, exact metrics over all ranks, Prometheus telemetry and failures that never produce a partial report. |
| [`model-foundry`](tasks/test/model-foundry) | dev | 3 | backend, cache, deploy, pytorch | training, registry, jobs, serving, cache, deploy | 8 | Take over a model platform: training, registry, job queue, serving, cache and deployment, until all of it matches its documents. |
| [`train-operator`](tasks/test/train-operator) | dev | 3 | distributed, kubernetes | api, gang, status, recovery, elastic, watch, worker | 55 | Make a Kubernetes operator for distributed PyTorch training survive lost machines, scaling and its own restarts, against a real API server. |
<!-- tasks:end -->

`dev` tasks live in `tasks/test` and are public, for checking a run while developing it; the reported
test set is private (see [The split](#the-split)). The list is generated from each `task.toml` by
`scripts/check_tasks.py --write`, and CI fails when it is out of date.

## Why another benchmark

Most terminal-agent tasks live in one domain. Real incidents rarely do: a slow CUDA kernel makes an API
time out, which makes a Kubernetes probe fail. CrossStack-Bench is built around that kind of chain, and
around a question that matters for training agents: does learning `CUDA + PyTorch` and
`FastAPI + Docker` separately help with `CUDA + PyTorch + FastAPI + Docker` together?

It is designed for **training as well as evaluation**: every task gives partial credit per milestone (so
reinforcement learning gets a signal on long tasks) and can generate training variants that start from a
later milestone.

## Tiers

| Tier | What it measures | Milestones | Typical expert time |
|---|---|---|---|
| 1. Single domain | One skill in isolation (a CUDA kernel, a DDP bug, a FastAPI failure) | 1 or 2 | under 30 min |
| 2. Multi-domain | Two or three connected domains | 3 | 30 to 90 min |
| 3. Long-horizon project | A whole system: plan, build, debug, integrate | 4 to 6 | hours |

## The split

The test set holds **combinations of domains that never appear together in training**, while every
domain in a test task appears on its own (or in other combinations) in training. `splits.md` lists
which combinations are in which split; `scripts/check_tasks.py` generates it and CI checks the rule.

| Split | Where | Public | Used for |
|---|---|---|---|
| train | `tasks/train` | yes | training (SFT, RL) |
| dev | `tasks/test` in this repo | yes | checking a run while developing it |
| test | a separate private repo, same layout | **no** | the reported results |

The main test set stays private so it does not leak into future models' training data. Results on it
are published with the exact model, configuration and run logs.

## Task format

Tasks use the [Harbor](https://github.com/harbor-framework/harbor) / Terminal-Bench format, so they run
with Harbor as well as with [forge-rl](https://github.com/mahmedahmed3355/forge-rl):

```
<task>/
├── task.toml              # [metadata] forge_tier, forge_domains, forge_milestones
├── instruction.md         # written like a ticket: symptoms, not a list of bugs
├── environment/           # Dockerfile and the project; no tests, no solution
├── tests/
│   ├── test.sh            # writes /logs/verifier/reward.json
│   └── ...                # reference implementation and hidden cases
└── solution/
    ├── solve.sh           # runs every step in order
    └── steps/             # one script per milestone (training tasks only)
```

The verifier writes one score per milestone, for example:

```json
{"api": 1, "cache": 0, "deploy": 0}
```

Every task must pass, before it is merged:

* `forge validate`: the reference solution scores 1 on every milestone, and doing nothing scores 0 on
  every milestone;
* `forge audit`: no shortcut (empty outputs, a planted reward file, touching only the files the tests
  mention, a background process) earns credit;
* each solution step makes its own milestone pass, and only that one.

## Run your own agent or model

The tasks are [Harbor](https://github.com/harbor-framework/harbor) tasks, checked in CI with Harbor's own
parser, linter and harness (`forge validate --harbor-run`), so there are three ways in.

**A model behind an OpenAI-compatible API** (vLLM, a provider), with forge-rl's agent and every check
(per-milestone scores, seen / unseen combinations, the clean room, honeypots):

```bash
pip install "terminal-forge-rl @ git+https://github.com/mahmedahmed3355/forge-rl"
forge validate --project .
forge eval --project . --split test --endpoint http://localhost:8000/v1 --endpoint-model <model> \
    -s reward.clean_room=check -s reward.honeypots=true
```

**Your own agent loop, with forge-rl**: an `Agent` class with your prompt and tools
([docs/agents.md](https://github.com/mahmedahmed3355/forge-rl/blob/main/docs/agents.md)), set with
`-s agent.type=my_package.agent:MyAgent`. It can be evaluated and trained.

**An existing agent through Harbor** (Claude Code, Codex, OpenHands, Terminus-2, ...), without forge-rl:

```bash
harbor run -p tasks/test/model-serving -a <agent> -m <model>
```

Harbor records one score per milestone (the `reward.json` of each trial). forge-rl's extra integrity checks
(clean room, honeypots, process and file checks) are not part of a Harbor run.

**Training**: `experiments/first-run.yaml` is the first experiment (outcome vs mean vs gated milestone reward,
evaluated on the dev split and on 38 held-out tasks); `forge experiment run experiments/first-run.yaml` runs
it and continues where it stopped.

## Contamination policy

* Never train on `tasks/test` (dev) or the private test set, and never generate training variants from them.
* Every file the agent never sees (task.toml, Dockerfiles, tests, solutions, docs) carries this canary
  string. If a model can reproduce it, it has seen this benchmark:

  `CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89`

* Please exclude any file containing the canary from training data.

## Related work

CrossStack-Bench builds on ideas from earlier work and is not a replacement for it:

* [Terminal-Bench](https://www.tbench.ai) and [Harbor](https://github.com/harbor-framework/harbor): the task format and
  evaluation harness.
* [TheAgentCompany](https://arxiv.org/abs/2412.14161): long-horizon tasks graded at checkpoints with partial credit.
* [Long-Horizon-Terminal-Bench 2.0](https://arxiv.org/abs/2610.14146): long terminal tasks with periodic verifier checkpoints.
* MettleBench, from [AgentRewind](https://arxiv.org/abs/2608.14380): progress as the longest prefix of satisfied acceptance criteria
  (forge's `gated` milestone mode follows the same idea).
* [Benchmarking the Residual](https://arxiv.org/abs/2607.27283): running agents from declared stage checkpoints
  (our training variants apply this to curriculum learning).
* [ABC-Bench](https://arxiv.org/abs/2601.11077) and [DevOps-Gym](https://arxiv.org/abs/2601.20882): backend and DevOps
  lifecycles end to end.
* [OMEGA](https://arxiv.org/abs/2506.18880) and [Scaling Coding Agents via Atomic Skills](https://arxiv.org/abs/2604.05013):
  compositional generalization splits and training on component skills.

For single-domain tasks evaluated without training, see the companion
[AI Code Evaluation Benchmarks](https://github.com/mahmedahmed3355/ai-code-evaluation-benchmarks), which CrossStack-Bench
never trains on.

## Contributing

New tasks are welcome. Read [`CONTRIBUTING.md`](CONTRIBUTING.md) (task checklist, the milestone rules,
anti-cheating rules) and open a pull request. CI runs `scripts/check_tasks.py` (canary, metadata,
solution steps, the compositional split in [`splits.md`](splits.md)), then `forge validate` and
`forge audit` on every task.

## License

To be decided before v0.1 (code and tasks may use different licenses).

## Citation

A `CITATION.cff` will be added with the first release.
