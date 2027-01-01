// Mean over the rows that are not ignored. Each block adds up its rows in shared memory and adds its
// partial sum and count to the totals; a second kernel divides.
#include "common.cuh"
#include "launchers.h"

namespace fx {

constexpr unsigned kReduceThreads = 256;

template <typename O>
__global__ void xent_reduce_kernel(const O* __restrict__ row_loss, const int64_t* __restrict__ target,
                                   O* __restrict__ total, unsigned long long* __restrict__ count_total,
                                   int64_t rows, int64_t ignore_index) {
  __shared__ O sum[kReduceThreads];
  __shared__ unsigned long long count[kReduceThreads];
  const int64_t r = static_cast<int64_t>(blockIdx.x) * blockDim.x + threadIdx.x;
  const bool valid = r < rows && target[r] != ignore_index;
  sum[threadIdx.x] = valid ? row_loss[r] : O(0);
  count[threadIdx.x] = valid ? 1ull : 0ull;
  for (unsigned stride = blockDim.x / 2; stride > 0; stride >>= 1) {
    if (threadIdx.x < stride) {
      sum[threadIdx.x] += sum[threadIdx.x + stride];
      count[threadIdx.x] += count[threadIdx.x + stride];
    }
    __syncthreads();
  }
  if (threadIdx.x == 0) {
    atomicAdd(total, sum[0]);
    atomicAdd(count_total, count[0]);
  }
}

template <typename O>
__global__ void xent_reduce_finish(O* __restrict__ loss, int64_t* __restrict__ n_valid) {
  const unsigned long long c = *reinterpret_cast<unsigned long long*>(n_valid);
  *n_valid = static_cast<int64_t>(c);
  *loss = c > 0 ? *loss / static_cast<O>(c) : O(0);
}

template <typename O>
static void run(const void* row_loss, const int64_t* target, void* loss, int64_t* n_valid, int64_t rows,
                int64_t ignore_index) {
  cudaMemset(loss, 0, sizeof(O));
  cudaMemset(n_valid, 0, sizeof(int64_t));
  const unsigned blocks = rows > 0 ? ceil_div(rows, kReduceThreads) : 1;
  xent_reduce_kernel<O><<<blocks, kReduceThreads>>>(static_cast<const O*>(row_loss), target, static_cast<O*>(loss),
                                                    reinterpret_cast<unsigned long long*>(n_valid), rows,
                                                    ignore_index);
  xent_reduce_finish<O><<<1, 1>>>(static_cast<O*>(loss), n_valid);
}

void launch_reduce(DType dtype, const void* row_loss, const int64_t* target, void* loss, int64_t* n_valid,
                   int64_t rows, int64_t ignore_index, cudaStream_t stream) {
  (void)stream;
  if (dtype == DType::F64) {
    run<double>(row_loss, target, loss, n_valid, rows, ignore_index);
  } else {
    run<float>(row_loss, target, loss, n_valid, rows, ignore_index);
  }
}

}  // namespace fx
