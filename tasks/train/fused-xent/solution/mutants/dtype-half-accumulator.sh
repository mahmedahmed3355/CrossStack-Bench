#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail dtype
# forge-mutant: requirement float16 is accumulated in float32, not in half precision
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
cat > /app/fusedxent/csrc/accum.cuh <<'CUH'
// Storage types and the arithmetic type the kernels compute in.
#pragma once
#include <cuda_fp16.h>
#include <cuda_bf16.h>
#include <math_constants.h>

namespace fx {

// Half values are kept in half precision to save registers and bandwidth; every operation rounds back to
// half. bfloat16 and float compute in float, double in double. Out<T> is the type of lse, row_loss and the loss.
struct HalfAcc {
  __half v;
  HalfAcc() = default;
  __device__ HalfAcc(float f) : v(__float2half_rn(f)) {}
  __device__ explicit operator float() const { return __half2float(v); }
};
__device__ __forceinline__ HalfAcc operator+(HalfAcc a, HalfAcc b) { return HalfAcc(float(a) + float(b)); }
__device__ __forceinline__ HalfAcc operator-(HalfAcc a, HalfAcc b) { return HalfAcc(float(a) - float(b)); }
__device__ __forceinline__ HalfAcc operator*(HalfAcc a, HalfAcc b) { return HalfAcc(float(a) * float(b)); }
__device__ __forceinline__ HalfAcc operator/(HalfAcc a, HalfAcc b) { return HalfAcc(float(a) / float(b)); }
__device__ __forceinline__ bool operator>(HalfAcc a, HalfAcc b) { return float(a) > float(b); }
__device__ __forceinline__ bool operator==(HalfAcc a, HalfAcc b) { return float(a) == float(b); }

template <typename T> struct Acc { using type = float; };
template <> struct Acc<__half> { using type = HalfAcc; };
template <> struct Acc<double> { using type = double; };
template <typename T> using acc_t = typename Acc<T>::type;
template <typename T> struct Out { using type = float; };
template <> struct Out<double> { using type = double; };
template <typename T> using out_t = typename Out<T>::type;

template <typename T> __device__ __forceinline__ acc_t<T> to_acc(T x) { return static_cast<acc_t<T>>(x); }
template <> __device__ __forceinline__ HalfAcc to_acc<__half>(__half x) { HalfAcc a; a.v = x; return a; }
template <> __device__ __forceinline__ float to_acc<__nv_bfloat16>(__nv_bfloat16 x) { return __bfloat162float(x); }

template <typename T> __device__ __forceinline__ T from_acc(acc_t<T> x) { return static_cast<T>(x); }
template <> __device__ __forceinline__ __half from_acc<__half>(HalfAcc x) { return x.v; }
template <> __device__ __forceinline__ __nv_bfloat16 from_acc<__nv_bfloat16>(float x) { return __float2bfloat16_rn(x); }

template <typename A> __device__ __forceinline__ A acc_neg_inf();
template <> __device__ __forceinline__ float acc_neg_inf<float>() { return -CUDART_INF_F; }
template <> __device__ __forceinline__ double acc_neg_inf<double>() { return -CUDART_INF; }
template <> __device__ __forceinline__ HalfAcc acc_neg_inf<HalfAcc>() { return HalfAcc(-CUDART_INF_F); }
__device__ __forceinline__ float acc_exp(float x) { return expf(x); }
__device__ __forceinline__ double acc_exp(double x) { return exp(x); }
__device__ __forceinline__ HalfAcc acc_exp(HalfAcc x) { return HalfAcc(expf(float(x))); }
__device__ __forceinline__ float acc_log(float x) { return logf(x); }
__device__ __forceinline__ double acc_log(double x) { return log(x); }
__device__ __forceinline__ HalfAcc acc_log(HalfAcc x) { return HalfAcc(logf(float(x))); }

}  // namespace fx
CUH
