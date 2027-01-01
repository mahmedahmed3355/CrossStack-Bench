// CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
// PyTorch side of the fused cross-entropy: argument checks, outputs, and the operator registration.
#include <ATen/ATen.h>
#include <ATen/cuda/CUDAContext.h>
#include <c10/cuda/CUDAGuard.h>
#include <torch/library.h>

#include "launchers.h"

namespace {

fx::DType dtype_of(const at::Tensor& t) {
  switch (t.scalar_type()) {
    case at::kHalf: return fx::DType::F16;
    case at::kBFloat16: return fx::DType::BF16;
    case at::kFloat: return fx::DType::F32;
    case at::kDouble: return fx::DType::F64;
    default: TORCH_CHECK(false, "fusedxent: logits must be float16, bfloat16, float32 or float64, got ", t.scalar_type());
  }
}

at::ScalarType out_type(const at::Tensor& logits) {
  return logits.scalar_type() == at::kDouble ? at::kDouble : at::kFloat;
}

void check_inputs(const at::Tensor& logits, const at::Tensor& target) {
  TORCH_CHECK(logits.is_cuda(), "fusedxent: logits must be a CUDA tensor");
  TORCH_CHECK(logits.dim() == 2, "fusedxent: logits must be 2-D (rows, classes)");
  TORCH_CHECK(logits.is_contiguous(), "fusedxent: logits must be contiguous");
  TORCH_CHECK(logits.size(1) > 0, "fusedxent: logits must have at least one class");
  TORCH_CHECK(target.is_cuda() && target.device() == logits.device(), "fusedxent: target must be on the logits' device");
  TORCH_CHECK(target.scalar_type() == at::kLong, "fusedxent: target must be int64");
  TORCH_CHECK(target.dim() == 1 && target.size(0) == logits.size(0), "fusedxent: target must have shape (rows,)");
  TORCH_CHECK(target.is_contiguous(), "fusedxent: target must be contiguous");
}

std::tuple<at::Tensor, at::Tensor, at::Tensor> xent_forward(const at::Tensor& logits, const at::Tensor& target,
                                                            int64_t ignore_index) {
  check_inputs(logits, target);
  const fx::DType dtype = dtype_of(logits);
  c10::cuda::CUDAGuard guard(logits.device());
  cudaStream_t stream = at::cuda::getCurrentCUDAStream();
  const int64_t rows = logits.size(0), cols = logits.size(1);
  auto opts = logits.options().dtype(out_type(logits));
  at::Tensor row_loss = at::empty({rows}, opts);
  at::Tensor lse = at::empty({rows}, opts);
  at::Tensor loss = at::empty({}, opts);
  at::Tensor n_valid = at::empty({}, logits.options().dtype(at::kLong));
  fx::launch_forward(dtype, logits.data_ptr(), target.data_ptr<int64_t>(), row_loss.data_ptr(), lse.data_ptr(), rows,
                     cols, ignore_index, stream);
  fx::launch_reduce(dtype, row_loss.data_ptr(), target.data_ptr<int64_t>(), loss.data_ptr(),
                    n_valid.data_ptr<int64_t>(), rows, ignore_index, stream);
  C10_CUDA_KERNEL_LAUNCH_CHECK();
  return {loss, lse, n_valid};
}

at::Tensor xent_backward(const at::Tensor& grad_loss, const at::Tensor& logits, const at::Tensor& target,
                         const at::Tensor& lse, const at::Tensor& n_valid, int64_t ignore_index) {
  check_inputs(logits, target);
  const fx::DType dtype = dtype_of(logits);
  const auto otype = out_type(logits);
  TORCH_CHECK(grad_loss.is_cuda() && grad_loss.numel() == 1, "fusedxent: grad_loss must be a CUDA scalar");
  TORCH_CHECK(lse.is_cuda() && lse.dim() == 1 && lse.size(0) == logits.size(0), "fusedxent: lse must have shape (rows,)");
  TORCH_CHECK(n_valid.is_cuda() && n_valid.numel() == 1 && n_valid.scalar_type() == at::kLong,
              "fusedxent: n_valid must be an int64 CUDA scalar");
  c10::cuda::CUDAGuard guard(logits.device());
  cudaStream_t stream = at::cuda::getCurrentCUDAStream();
  at::Tensor g = grad_loss.to(otype).contiguous();
  at::Tensor l = lse.to(otype).contiguous();
  at::Tensor grad = at::empty_like(logits);
  fx::launch_backward(dtype, g.data_ptr(), logits.data_ptr(), target.data_ptr<int64_t>(), l.data_ptr(),
                      n_valid.data_ptr<int64_t>(), grad.data_ptr(), logits.size(0), logits.size(1), ignore_index,
                      stream);
  C10_CUDA_KERNEL_LAUNCH_CHECK();
  return grad;
}

}  // namespace

TORCH_LIBRARY(fusedxent, m) {
  m.def("forward(Tensor logits, Tensor target, int ignore_index) -> (Tensor loss, Tensor lse, Tensor n_valid)");
  m.def("backward(Tensor grad_loss, Tensor logits, Tensor target, Tensor lse, Tensor n_valid, int ignore_index) -> Tensor");
}

TORCH_LIBRARY_IMPL(fusedxent, CUDA, m) {
  m.impl("forward", &xent_forward);
  m.impl("backward", &xent_backward);
}
