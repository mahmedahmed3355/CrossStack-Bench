// Backward: grad = grad_loss * (softmax - one_hot(target)) / n_valid, elementwise over rows * cols.
// Each thread handles four consecutive elements per iteration.
#include "accum.cuh"
#include "common.cuh"
#include "launch.h"
#include "launchers.h"

namespace fx {

template <typename T>
__global__ void xent_backward_kernel(const out_t<T>* __restrict__ grad_loss, const T* __restrict__ logits,
                                     const int64_t* __restrict__ target, const out_t<T>* __restrict__ lse,
                                     const int64_t* __restrict__ n_valid, T* __restrict__ grad, int64_t rows,
                                     int64_t cols, int64_t ignore_index) {
  using A = acc_t<T>;
  const int64_t numel = rows * cols;
  const int64_t n = *n_valid;
  const A scale = n > 0 ? static_cast<A>(*grad_loss) / static_cast<A>(n) : A(0);
  const int64_t stride = static_cast<int64_t>(blockDim.x) * gridDim.x * 4;
  const int64_t full = numel / 4 * 4;
  for (int64_t base = (static_cast<int64_t>(blockIdx.x) * blockDim.x + threadIdx.x) * 4; base < full; base += stride) {
    for (int k = 0; k < 4; ++k) {
      const int64_t i = base + k;
      const int64_t row = i / cols;
      const int64_t col = i - row * cols;
      const int64_t t = target[row];
      A g = A(0);
      if (t != ignore_index) {
        A p = acc_exp(to_acc<T>(logits[i]) - static_cast<A>(lse[row]));
        g = ((col == t ? A(1) : A(0)) - p) * scale;
      }
      grad[i] = from_acc<T>(g);
    }
  }
}

template <typename T>
static void run(const void* grad_loss, const void* logits, const int64_t* target, const void* lse,
                const int64_t* n_valid, void* grad, int64_t rows, int64_t cols, int64_t ignore_index,
                cudaStream_t stream) {
  const int64_t numel = rows * cols;
  if (numel == 0) return;
  LaunchConfig cfg = backward_config(numel);
  xent_backward_kernel<T><<<cfg.blocks, cfg.threads, 0, stream>>>(
      static_cast<const out_t<T>*>(grad_loss), static_cast<const T*>(logits), target,
      static_cast<const out_t<T>*>(lse), n_valid, static_cast<T*>(grad), rows, cols, ignore_index);
}

void launch_backward(DType dtype, const void* grad_loss, const void* logits, const int64_t* target, const void* lse,
                     const int64_t* n_valid, void* grad, int64_t rows, int64_t cols, int64_t ignore_index,
                     cudaStream_t stream) {
  switch (dtype) {
    case DType::F16: run<__half>(grad_loss, logits, target, lse, n_valid, grad, rows, cols, ignore_index, stream); break;
    case DType::BF16: run<__nv_bfloat16>(grad_loss, logits, target, lse, n_valid, grad, rows, cols, ignore_index, stream); break;
    case DType::F32: run<float>(grad_loss, logits, target, lse, n_valid, grad, rows, cols, ignore_index, stream); break;
    case DType::F64: run<double>(grad_loss, logits, target, lse, n_valid, grad, rows, cols, ignore_index, stream); break;
  }
}

}  // namespace fx
