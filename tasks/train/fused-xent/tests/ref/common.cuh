// CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
// Shared device helpers for the fused cross-entropy kernels.
#pragma once
#include <cuda_runtime.h>
#include <cstdint>

namespace fx {

// A running (max, sum of exp(x - max)) pair for a numerically stable logsumexp.
template <typename A>
struct MaxSum {
  A m;
  A s;
};

inline unsigned ceil_div(int64_t a, int64_t b) { return static_cast<unsigned>((a + b - 1) / b); }

}  // namespace fx
