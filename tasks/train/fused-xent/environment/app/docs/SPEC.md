# fusedxent: fused softmax + cross-entropy for PyTorch

`fusedxent` computes the mean cross-entropy of a batch of logits in one fused CUDA operator, without
materializing the probabilities, and its gradient in a second one. `train/` trains a small language model
with it. This document is the reference: everything the operator, the wrapper and the training step must
do is written here.

## 1. Layout

| File | What it is | May change |
|---|---|---|
| `fusedxent/_build.py` | builds and loads the extension (`torch.utils.cpp_extension.load`) | yes |
| `fusedxent/csrc/ops.cpp` | argument checks, outputs, registration of `torch.ops.fusedxent.*` | yes |
| `fusedxent/csrc/forward.cu` | forward kernel: `launch_forward` | yes |
| `fusedxent/csrc/reduce.cu` | loss reduction kernel: `launch_reduce` | yes |
| `fusedxent/csrc/backward.cu` | backward kernel: `launch_backward` | yes |
| `fusedxent/csrc/accum.cuh` | storage types, the arithmetic type and the conversions | yes |
| `fusedxent/csrc/launch.h` | launch configurations | yes |
| `fusedxent/function.py` | the autograd wrapper and `cross_entropy()` | yes |
| `train/step.py` | the training loop | yes |
| `fusedxent/csrc/launchers.h` | the C interface between `ops.cpp` and the kernels | no |
| `fusedxent/csrc/common.cuh`, `fusedxent/__init__.py`, `train/model.py`, `train/data.py`, `train/__main__.py`, `bench/`, `configs/`, `docs/` | fixed | no |

Keep the extension in exactly these source files, with the functions declared in `launchers.h`: each file
must work with the others as this document describes them, because each part is also checked on its own.

## 2. The operators

`fusedxent._build.load()` compiles the sources (ninja, the visible GPU's architecture) and loads the
library; the operators are then registered for CUDA tensors as:

```
fusedxent::forward(Tensor logits, Tensor target, int ignore_index) -> (Tensor loss, Tensor lse, Tensor n_valid)
fusedxent::backward(Tensor grad_loss, Tensor logits, Tensor target, Tensor lse, Tensor n_valid, int ignore_index) -> Tensor
```

Inputs: `logits` is a contiguous 2-D CUDA tensor `(rows, classes)` of float16, bfloat16, float32 or float64,
with `classes >= 1` (`rows` may be 0). `target` is a contiguous int64 CUDA tensor of shape `(rows,)` on the
same device, with values in `[0, classes)` or equal to `ignore_index`. `ignore_index` is any integer
(negative or a valid class). Anything else (CPU tensors, a non-contiguous `logits`, an int32 `target`, a
length mismatch, another number of dimensions) raises an error.

`forward` returns, with O = float64 for float64 logits and float32 otherwise:

* `lse`: shape `(rows,)`, type O: `lse[r] = log(sum_c exp(logits[r, c]))`, exact for any magnitude of the
  logits (no overflow: it must work for logits around 100 in float32 and for 70,000 classes);
* `loss`: a 0-d tensor of type O: the mean of `lse[r] - logits[r, target[r]]` over the rows whose target is
  not `ignore_index`, and **0** when there is no such row;
* `n_valid`: a 0-d int64 tensor, the number of those rows.

`backward` returns `grad`, with the dtype and shape of `logits`:
`grad[r, c] = grad_loss * (softmax(logits[r])[c] - (c == target[r])) / n_valid`, 0 for ignored rows and
everywhere when `n_valid` is 0. `grad_loss` is a CUDA scalar (any floating dtype); `lse` and `n_valid` are
the values `forward` returned.

## 3. Numerics and dtypes

* float16 and bfloat16 values are loaded into float32 and all arithmetic is done in float32; float64 is
  computed in float64. `lse`, `loss` and the intermediate row losses are never kept in half precision.
* A float16 or bfloat16 gradient is the float32 result rounded **to nearest, ties to even**. Results are
  checked within one unit in the last place of a float64 reference, and the rounding must not be biased.
* float32 results are checked against a float64 reference with a relative error of about 1e-6 on `lse` and
  1e-4 on the gradient; float64 results must pass `torch.autograd.gradcheck`.

## 4. Determinism and streams

* The same inputs give **bit-identical** `loss`, `lse` and `grad` on every call (no atomics whose order can
  vary in floating-point sums).
* Every kernel runs on the caller's current stream (`at::cuda::getCurrentCUDAStream()`), and nothing relies
  on the legacy default stream: a call made on a busy side stream must return the right result.

## 5. Speed and memory

The target, on the GPU the code runs on: with float16 logits of shape (4096, 32000), forward + backward
(`cross_entropy(x, t).backward()`) takes at most **0.80 times** the naive baseline `bench/baseline.py`
(float32 `log_softmax` + `nll_loss`). Both are timed the same way: CUDA events around forward + backward,
median of 20 repetitions after 3 warm-up runs, best of 3 rounds. The forward pass must not materialize the
probabilities: it may allocate at most 2% of the size of the logits. `python -m bench` prints the ratio.

## 6. The Python API

`fusedxent.cross_entropy(logits, target, ignore_index=-100)` returns the loss of section 2 as a tensor that
supports autograd (the gradient flows back to `logits`, scaled by the gradient of the loss, e.g.
`(3 * loss).backward()`). It accepts any 2-D CUDA `logits` of the four dtypes, including non-contiguous
views, and a `target` of any integer dtype. It always computes through `torch.ops.fusedxent.forward` and
`torch.ops.fusedxent.backward`, for every dtype: no PyTorch softmax, log-softmax, logsumexp, exp, log,
NLL or cross-entropy on the way.

## 7. The training step

`train.step.train(config)` trains `train.model.TinyLM` on `train.data.batches(config, device)` with SGD
(`lr`), seeded with `config["seed"]`, for one update per batch, and returns the loss of every step as
floats. Logits are cast to `config["logits_dtype"]` (float32 by default); the model predicts token `t + 1`
from the tokens up to `t`, and padding (`config["pad_id"]`) is never a target. With the same config, the
losses match a run that uses `torch.nn.functional.cross_entropy` instead of the fused operator (to within
about 2e-4 relative in float32). `python -m train --config configs/tiny.json` prints them.
