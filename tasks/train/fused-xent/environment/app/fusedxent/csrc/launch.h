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
  (void)rows;
  (void)cols;
  return {1, 32};
}

inline LaunchConfig backward_config(int64_t numel) {
  (void)numel;
  return {1, 32};
}

}  // namespace fx
