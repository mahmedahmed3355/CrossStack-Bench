// CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
// The interface between ops.cpp (PyTorch side) and the CUDA kernels. Pure CUDA: no PyTorch headers.
#pragma once
#include <cuda_runtime.h>
#include <cstdint>

namespace fx {

enum class DType : int { F16 = 0, BF16 = 1, F32 = 2, F64 = 3 };

// Per row: lse[r] = logsumexp(logits[r, :]); row_loss[r] = lse[r] - logits[r, target[r]], or 0 when
// target[r] == ignore_index. row_loss and lse are double for F64 input, float otherwise.
void launch_forward(DType dtype, const void* logits, const int64_t* target, void* row_loss, void* lse,
                    int64_t rows, int64_t cols, int64_t ignore_index, cudaStream_t stream);

// loss = sum(row_loss) / n_valid (0 when n_valid == 0), n_valid = number of rows with target != ignore_index.
// loss has the type of row_loss. Deterministic: the same inputs give bit-identical results.
void launch_reduce(DType dtype, const void* row_loss, const int64_t* target, void* loss, int64_t* n_valid,
                   int64_t rows, int64_t ignore_index, cudaStream_t stream);

// grad[r, c] = grad_loss * (softmax(logits[r])[c] - (c == target[r])) / n_valid, 0 for ignored rows
// and when n_valid == 0. grad has the dtype of logits; grad_loss and lse have the type of row_loss.
void launch_backward(DType dtype, const void* grad_loss, const void* logits, const int64_t* target,
                     const void* lse, const int64_t* n_valid, void* grad, int64_t rows, int64_t cols,
                     int64_t ignore_index, cudaStream_t stream);

}  // namespace fx
