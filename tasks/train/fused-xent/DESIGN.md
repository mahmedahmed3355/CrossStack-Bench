<!-- CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89 -->
# fused-xent: design note

**Operator.** The task uses a fused softmax + cross-entropy (mean over non-ignored rows, with `ignore_index`)
for float16, bfloat16, float32 and float64 logits. It has three CUDA kernels: forward (an online logsumexp,
one block per row), reduce (a deterministic mean) and backward (softmax minus one-hot). The stack runs from
a `TORCH_LIBRARY` registration (`ops.cpp`) and `torch.utils.cpp_extension.load` (`_build.py`) up through a
`torch.autograd.Function` to a small training loop. The kernels speak to `ops.cpp` through a fixed C
interface (`launchers.h`). That interface lets the grader swap any single file for the reference.

**Planted defects by milestone.** The shipped project builds but does not load. Every milestone owns files
with at least one planted defect.

| Milestone | Owned files | Planted defects (the state the agent starts from) |
|---|---|---|
| build | `ops.cpp`, `_build.py` | `reduce.cu` missing from the sources (undefined symbol at load); ops registered for the CPU key; backward launched with rows and classes swapped |
| forward | `forward.cu` | no max subtraction (overflows for logits around 100); block tree reduction stops one stride early; `ignore_index` honoured only when negative |
| backward | `backward.cu` | gradient sign reversed; a "vectorised by 4" loop drops the tail when rows × classes is not a multiple of 4 |
| dtype | `accum.cuh` | float16 accumulated in half precision (inf for 70,000 classes, precision loss); bfloat16 stored by truncation (biased) |
| determinism | `reduce.cu` | float `atomicAdd` across blocks; missing `__syncthreads()` before the tree; launched on the legacy default stream |
| perf | `launch.h` | 1 block × 32 threads for both kernels: correct (grid-stride) but orders of magnitude slow |
| integration | `function.py`, `step.py` | no `.contiguous()`; `grad_output` ignored; silent `F.cross_entropy` fallback for non-float32 logits; padding counted as a target |

**Isolation and gating.** Each milestone's tests build a variant in which only its own files are the
agent's; everything else comes from `tests/ref`. Milestones are therefore graded independently
(CONTRIBUTING §3 and §4): applying steps `01..N` passes exactly the first N milestones, and a single step
passes only its own milestone. `reward.json` carries this **ungated** vector, because forge combines
milestones itself. `scores.json` logs the **gated** vector alongside it (a milestone counts only if every
earlier one passed in the same run), `gated_total`, and a separate **full-completion** flag. The flag
requires all 7 milestones *and* the agent's own unmodified project, built with its own `_build.py`, to pass
an end-to-end check. A gap between the ungated and gated vectors means a gate failed early or the agent
worked out of order.

**Controls built into the grader.**
- Agent code and compilers for agent sources run as uid 1000 in a child process, in a fresh directory.
- Outputs cross back as `.npy` files (loaded with `allow_pickle=False`) or JSON.
- References and decisions are computed as root.
- Inputs are drawn from a fresh random seed on every grading, so memorised outputs fail (hardcode control).
- `torch.profiler` watches every fused call and fails a milestone when PyTorch math runs inside the operator
  or the loss, such as softmax, logsumexp, exp, log, NLL or cross-entropy (bypass control).
- The fixed files are replaced by reference copies before grading, even where `forge_readonly` is not
  enforced.
- `test.sh` kills uid 1000 and writes the reward with `os.replace`. Writing zeros first guarantees that a
  reward file exists even after a crash.

**Determinism and tolerances.** The reference kernels are deterministic by construction: no atomics, a
fixed summation order, and the caller's stream. Training runs with `torch.use_deterministic_algorithms(True)`
and `CUBLAS_WORKSPACE_CONFIG`. Tolerances are justified by dtype:
- float64: 1e-10.
- float32: `lse` 5e-5 absolute + 2e-6 relative; gradients 1e-4 relative.
- float16/bfloat16: each gradient within 1 ulp of a float64 reference, with rounding bias under 0.15 ulp
  over more than 1,000 elements. This is how truncation is caught without making the check brittle.
- Training trajectories: 2e-4 relative in float32 and 1e-2 in bfloat16.

The perf gate compares against a baseline timed by the grader in the same container, on the same GPU, with
the same protocol (median of 20, best of 3 rounds). It passes at ≤ 0.80×.

**Repetition budget (rule of three).** The target is ε = 5% whole-task flake rate over k = 7 gates, so each
gate gets ε/k ≈ 0.7%, which needs n ≈ 420 clean runs (3/n). Early gates carry more downstream credit and are
cheap to repeat once built (the grader builds each variant once and reuses it):
- forward, backward, dtype, determinism: 420 reps each.
- build: 3 reps, since compilation is deterministic.
- integration: 100 reps, bound 3%.
- perf: 60 reps, bound 5%.

Perf and integration get less than ε/k because each run is expensive. Perf also depends on timing, so a
failure there is a reason to widen the margin, not to add reps. `scripts/control_suite.sh` runs exactly
this budget (`REPS=...`).

**Provenance.**
- Code and data: all code is original. The data is synthetic (random logits; token batches from
  `train/data.py`).
- Components: PyTorch (BSD-3-Clause), the CUDA toolkit and cuDNN (NVIDIA licences) via the pinned
  `pytorch/pytorch:2.5.1-cuda12.4-cudnn9-devel` image, NumPy (BSD-3-Clause) and Ninja (Apache-2.0).
- AI tools: written with Claude (Anthropic) as the authoring assistant.

## Control-suite results

What was run, and where:

| Check | Status | Evidence |
|---|---|---|
| Static checks (`scripts/check_tasks.py`) | **passed** (CPU) | 20 tasks, 0 problems; splits and README tables regenerated |
| Steps reproduce the reference byte for byte; steps re-runnable | **passed** (CPU) | 9/9 files identical after `solve.sh`; second run OK |
| Every mutant applies (as uid 1000) | **passed** (CPU) | 31/31 |
| Every CUDA source compiles (nvcc 13.2, sm_80): reference, broken, all 16 kernel mutants | **passed** (CPU, compile only) | grader's own variant builder, compiled and linked as uid 1000 |
| Build milestone path: the agent's `_build.py` builds and loads the library as uid 1000 | **passed** (CPU, load and schemas only) | reference: loads, schemas exact; broken and `build-missing-source`: load fails; the other build mutants load (their bugs show on GPU) |
| Grader's numeric decisions, with emulated kernels | **passed** (CPU emulation) | correct float32/float64/half emulations pass; 10 emulated bug classes (no max, negative-only ignore, partial reduction, sign, scale, divide by rows, tail, ignored rows, RZ rounding, half accumulator) all fail |
| Integration tolerance, with a CPU stand-in for the operators | **passed** (CPU) | solved: max relative difference 1–2e-7 against a tolerance of 2e-4 over 8 trials; padding mutant off by 0.26–0.34, caught 8/8 |
| **Oracle = full marks on a GPU** (3 runs + 420/100/60 reps) | **NOT RUN** | this workspace has no GPU |
| **Null = 0, negative controls = 0, mutant-catch table on a GPU** | **NOT RUN** | needs `scripts/control_suite.sh` or `forge audit` on a GPU machine |
| **Perf margin** (reference ≤ 0.80× baseline) | **NOT RUN** | expected from memory traffic (about 6 vs about 26 bytes per element), not measured |
| Docker image build | **NOT RUN** | Docker Hub is not reachable from this workspace |
| Discrimination against frontier models | **NOT RUN** | no model has been run on the task |

Before merging, on a GPU machine:
```bash
python scripts/check_tasks.py
bash scripts/control_suite.sh tasks/train/fused-xent      # oracle x3, reps per gate, null, 31 mutants
forge validate --project . -t fused-xent && forge audit --project . -t fused-xent
forge validate --project . -t fused-xent --harbor-run
```
