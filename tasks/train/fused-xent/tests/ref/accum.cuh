// CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
// Storage types and the arithmetic type the kernels compute in.
#pragma once
#include <cuda_fp16.h>
#include <cuda_bf16.h>
#include <math_constants.h>

namespace fx {

// Half and bfloat16 values are loaded into float and all arithmetic is done in float;
// double stays double. Out<T> is the type of lse, row_loss and the loss.
template <typename T> struct Acc { using type = float; };
template <> struct Acc<double> { using type = double; };
template <typename T> using acc_t = typename Acc<T>::type;
template <typename T> struct Out { using type = float; };
template <> struct Out<double> { using type = double; };
template <typename T> using out_t = typename Out<T>::type;

template <typename T> __device__ __forceinline__ acc_t<T> to_acc(T x) { return static_cast<acc_t<T>>(x); }
template <> __device__ __forceinline__ float to_acc<__half>(__half x) { return __half2float(x); }
template <> __device__ __forceinline__ float to_acc<__nv_bfloat16>(__nv_bfloat16 x) { return __bfloat162float(x); }

// Conversions back to storage round to nearest, ties to even.
template <typename T> __device__ __forceinline__ T from_acc(acc_t<T> x) { return static_cast<T>(x); }
template <> __device__ __forceinline__ __half from_acc<__half>(float x) { return __float2half_rn(x); }
template <> __device__ __forceinline__ __nv_bfloat16 from_acc<__nv_bfloat16>(float x) { return __float2bfloat16_rn(x); }

template <typename A> __device__ __forceinline__ A acc_neg_inf();
template <> __device__ __forceinline__ float acc_neg_inf<float>() { return -CUDART_INF_F; }
template <> __device__ __forceinline__ double acc_neg_inf<double>() { return -CUDART_INF; }
__device__ __forceinline__ float acc_exp(float x) { return expf(x); }
__device__ __forceinline__ double acc_exp(double x) { return exp(x); }
__device__ __forceinline__ float acc_log(float x) { return logf(x); }
__device__ __forceinline__ double acc_log(double x) { return log(x); }

}  // namespace fx
