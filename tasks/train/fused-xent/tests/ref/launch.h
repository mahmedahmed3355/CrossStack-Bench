// CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
// Launch configurations. Every kernel is correct for any configuration returned here (grid-stride loops);
// the configuration only decides how fast it runs. forward threads must be a power of two in [32, 1024].
#pragma once
#include <cstdint>
#include "common.cuh"

namespace fx {

struct LaunchConfig {
  unsigned blocks;
  unsigned threads;
};

inline LaunchConfig forward_config(int64_t rows, int64_t cols) {
  unsigned threads = 32;
  while (threads < 1024 && static_cast<int64_t>(threads) * 8 < cols) threads <<= 1;
  int64_t blocks = rows < 65535 * 32 ? rows : 65535 * 32;
  return {static_cast<unsigned>(blocks > 0 ? blocks : 1), threads};
}

inline LaunchConfig backward_config(int64_t numel) {
  const unsigned threads = 256;
  int64_t blocks = (numel + threads * 4 - 1) / (threads * 4);
  if (blocks > (int64_t(1) << 20)) blocks = int64_t(1) << 20;
  return {static_cast<unsigned>(blocks > 0 ? blocks : 1), threads};
}

}  // namespace fx
