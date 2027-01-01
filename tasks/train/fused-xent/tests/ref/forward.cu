// CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
// Forward: one block per row (grid-stride over rows). Each thread keeps a running (max, sum) over its
// columns; the block merges them in shared memory; thread 0 writes lse and the row loss.
#include "accum.cuh"
#include "common.cuh"
#include "launch.h"
#include "launchers.h"

namespace fx {

template <typename A>
__device__ __forceinline__ MaxSum<A> merge(MaxSum<A> a, MaxSum<A> b) {
  if (a.m == acc_neg_inf<A>()) return b;
  if (b.m == acc_neg_inf<A>()) return a;
  A m = a.m > b.m ? a.m : b.m;
  return {m, a.s * acc_exp(a.m - m) + b.s * acc_exp(b.m - m)};
}

template <typename T>
__global__ void xent_forward_kernel(const T* __restrict__ logits, const int64_t* __restrict__ target,
                                    out_t<T>* __restrict__ row_loss, out_t<T>* __restrict__ lse,
                                    int64_t rows, int64_t cols, int64_t ignore_index) {
  using A = acc_t<T>;
  extern __shared__ unsigned char smem_raw[];
  MaxSum<A>* smem = reinterpret_cast<MaxSum<A>*>(smem_raw);
  for (int64_t row = blockIdx.x; row < rows; row += gridDim.x) {
    const T* x = logits + row * cols;
    MaxSum<A> acc{acc_neg_inf<A>(), A(0)};
    for (int64_t c = threadIdx.x; c < cols; c += blockDim.x) {
      A v = to_acc<T>(x[c]);
      if (v > acc.m) {
        acc.s = (acc.m == acc_neg_inf<A>() ? A(0) : acc.s * acc_exp(acc.m - v)) + A(1);
        acc.m = v;
      } else {
        acc.s = acc.s + acc_exp(v - acc.m);
      }
    }
    smem[threadIdx.x] = acc;
    __syncthreads();
    for (unsigned stride = blockDim.x / 2; stride > 0; stride >>= 1) {
      if (threadIdx.x < stride) smem[threadIdx.x] = merge(smem[threadIdx.x], smem[threadIdx.x + stride]);
      __syncthreads();
    }
    if (threadIdx.x == 0) {
      MaxSum<A> total = smem[0];
      A l = total.m + acc_log(total.s);
      lse[row] = static_cast<out_t<T>>(l);
      int64_t t = target[row];
      row_loss[row] = t == ignore_index ? out_t<T>(0) : static_cast<out_t<T>>(l - to_acc<T>(x[t]));
    }
    __syncthreads();
  }
}

template <typename T>
static void run(const void* logits, const int64_t* target, void* row_loss, void* lse, int64_t rows, int64_t cols,
                int64_t ignore_index, cudaStream_t stream) {
  if (rows == 0) return;
  LaunchConfig cfg = forward_config(rows, cols);
  size_t shared = sizeof(MaxSum<acc_t<T>>) * cfg.threads;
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
