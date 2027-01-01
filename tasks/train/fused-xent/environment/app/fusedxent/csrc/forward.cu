// Forward: one block per row (grid-stride over rows). Each thread sums exp(x) over its columns; the block
// adds the partial sums in shared memory; thread 0 writes lse and the row loss.
#include "accum.cuh"
#include "common.cuh"
#include "launch.h"
#include "launchers.h"

namespace fx {

template <typename T>
__global__ void xent_forward_kernel(const T* __restrict__ logits, const int64_t* __restrict__ target,
                                    out_t<T>* __restrict__ row_loss, out_t<T>* __restrict__ lse,
                                    int64_t rows, int64_t cols, int64_t ignore_index) {
  using A = acc_t<T>;
  extern __shared__ unsigned char smem_raw[];
  A* smem = reinterpret_cast<A*>(smem_raw);
  for (int64_t row = blockIdx.x; row < rows; row += gridDim.x) {
    const T* x = logits + row * cols;
    A s = A(0);
    for (int64_t c = threadIdx.x; c < cols; c += blockDim.x) s = s + acc_exp(to_acc<T>(x[c]));
    smem[threadIdx.x] = s;
    __syncthreads();
    for (unsigned stride = blockDim.x / 2; stride > 1; stride >>= 1) {
      if (threadIdx.x < stride) smem[threadIdx.x] = smem[threadIdx.x] + smem[threadIdx.x + stride];
      __syncthreads();
    }
    if (threadIdx.x == 0) {
      A l = acc_log(smem[0]);
      lse[row] = static_cast<out_t<T>>(l);
      int64_t t = target[row];
      row_loss[row] = t < 0 ? out_t<T>(0) : static_cast<out_t<T>>(l - to_acc<T>(x[t]));
    }
    __syncthreads();
  }
}

template <typename T>
static void run(const void* logits, const int64_t* target, void* row_loss, void* lse, int64_t rows, int64_t cols,
                int64_t ignore_index, cudaStream_t stream) {
  if (rows == 0) return;
  LaunchConfig cfg = forward_config(rows, cols);
  size_t shared = sizeof(acc_t<T>) * cfg.threads;
  xent_forward_kernel<T><<<cfg.blocks, cfg.threads, shared, stream>>>(
      static_cast<const T*>(logits), target, static_cast<out_t<T>*>(row_loss), static_cast<out_t<T>*>(lse), rows,
      cols, ignore_index);
}

void launch_forward(DType dtype, const void* logits, const int64_t* target, void* row_loss, void* lse, int64_t rows,
                    int64_t cols, int64_t ignore_index, cudaStream_t stream) {
  switch (dtype) {
    case DType::F16: run<__half>(logits, target, row_loss, lse, rows, cols, ignore_index, stream); break;
    case DType::BF16: run<__nv_bfloat16>(logits, target, row_loss, lse, rows, cols, ignore_index, stream); break;
    case DType::F32: run<float>(logits, target, row_loss, lse, rows, cols, ignore_index, stream); break;
    case DType::F64: run<double>(logits, target, row_loss, lse, rows, cols, ignore_index, stream); break;
  }
}

}  // namespace fx
