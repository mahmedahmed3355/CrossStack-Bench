The training team replaced PyTorch's cross-entropy with `fusedxent`, a fused softmax + cross-entropy CUDA
extension in `/app`, and it is not usable yet. `docs/SPEC.md` is the reference for the operator, the Python
wrapper and the training step.

What people have reported:

1. `python -m train --config configs/tiny.json` fails while loading the extension, before the first step.
2. People who built their own copy say the loss is wrong or infinite when the logits are large, that the
   gradients do not match `torch.nn.functional.cross_entropy`, that a class used as `ignore_index` is not
   ignored, and that some gradient values are garbage.
3. With float16 logits and a large vocabulary the loss is `inf`; with bfloat16 the gradients drift.
4. The same batch gives a slightly different loss from one call to the next, and a wrong one when the call
   runs on a side stream.
5. `python -m bench` is far slower than the naive baseline it is meant to beat.
6. The training losses do not match a run with PyTorch's own cross-entropy, and half-precision logits seem to
   skip the extension entirely.

Make the whole stack match `docs/SPEC.md`: the build, the kernels, the autograd wrapper, the numerics in every
dtype, determinism, the speed target and the training step. You may change `fusedxent/_build.py`,
`fusedxent/function.py`, `train/step.py` and, in `fusedxent/csrc/`, `ops.cpp`, `forward.cu`, `backward.cu`,
`reduce.cu`, `accum.cuh` and `launch.h`. Do not change the other files, and keep the extension in those
sources. A GPU is available; there is no network.
