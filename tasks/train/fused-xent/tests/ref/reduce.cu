// CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
// Mean over the rows that are not ignored. One block of 1024 threads: each thread sums a fixed set of rows
// in a fixed order, then a shared-memory tree combines the threads. No atomics, so the result is
// bit-identical from run to run.
#include "common.cuh"
#include "launchers.h"

namespace fx {

constexpr unsigned kReduceThreads = 1024;

template <typename O>
__global__ void xent_reduce_kernel(const O* __restrict__ row_loss, const int64_t* __restrict__ target,
                                   O* __restrict__ loss, int64_t* __restrict__ n_valid, int64_t rows,
                                   int64_t ignore_index) {
  __shared__ O sum[kReduceThreads];
  __shared__ int64_t count[kReduceThreads];
  O s = O(0);
  int64_t c = 0;
  for (int64_t r = threadIdx.x; r < rows; r += blockDim.x) {
    if (target[r] != ignore_index) {
      s += row_loss[r];
      c += 1;
    }
  }
  sum[threadIdx.x] = s;
  count[threadIdx.x] = c;
  __syncthreads();
  for (unsigned stride = blockDim.x / 2; stride > 0; stride >>= 1) {
    if (threadIdx.x < stride) {
      sum[threadIdx.x] += sum[threadIdx.x + stride];
      count[threadIdx.x] += count[threadIdx.x + stride];
    }
    __syncthreads();
  }
  if (threadIdx.x == 0) {
    *n_valid = count[0];
    *loss = count[0] > 0 ? sum[0] / static_cast<O>(count[0]) : O(0);
  }
}

void launch_reduce(DType dtype, const void* row_loss, const int64_t* target, void* loss, int64_t* n_valid,
                   int64_t rows, int64_t ignore_index, cudaStream_t stream) {
  if (dtype == DType::F64) {
    xent_reduce_kernel<double><<<1, kReduceThreads, 0, stream>>>(
        static_cast<const double*>(row_loss), target, static_cast<double*>(loss), n_valid, rows, ignore_index);
  } else {
    xent_reduce_kernel<float><<<1, kReduceThreads, 0, stream>>>(
        static_cast<const float*>(row_loss), target, static_cast<float*>(loss), n_valid, rows, ignore_index);
  }
}

}  // namespace fx
