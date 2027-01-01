# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Runs as uid 1000 inside one variant directory, next to the agent's code. It only produces outputs: it
loads the inputs check.py wrote (.npy, never pickles), calls the operators, and writes every output as .npy
plus facts in result.json. check.py (root) computes the reference and decides; nothing here is trusted.

    python3 probe.py <mode> <variant dir>
"""

import json
import os
import sys
import time
import traceback
from pathlib import Path

import numpy as np
import torch

MODE, VDIR = sys.argv[1], Path(sys.argv[2])
IN, OUT = VDIR / "in", VDIR / "out"
OUT.mkdir(exist_ok=True)
RESULT = {"mode": MODE, "errors": {}}
DTYPES = {"float16": torch.float16, "bfloat16": torch.bfloat16, "float32": torch.float32, "float64": torch.float64}
SPEC = json.loads((IN / "spec.json").read_text())

# Math on the logits that the fused operators must never hand off to PyTorch (the bypass control).
FORBIDDEN_IN_OPS = ("softmax", "logsumexp", "nll_loss", "cross_entropy", "aten::exp", "aten::log", "aten::max",
                    "aten::amax", "aten::sum", "aten::mean", "aten::gather", "aten::sub", "aten::div", "aten::mul",
                    "aten::add", "aten::where", "aten::scatter", "aten::index", "aten::mm", "aten::matmul",
                    "aten::addmm", "aten::bmm", "aten::take")
FORBIDDEN_IN_TRAINING = ("softmax", "logsumexp", "nll_loss", "cross_entropy", "aten::exp", "aten::log")
FORBIDDEN_KERNELS = ("softmax", "logsumexp", "nll", "cross_entropy", "reduce_kernel", "gemm", "gatherTopK")


def save(name, tensor):
    t = tensor.detach()
    if t.dtype in (torch.float16, torch.bfloat16):
        t = t.float()                          # exact: every half / bfloat16 value is a float32 value
    np.save(OUT / f"{name}.npy", t.cpu().numpy(), allow_pickle=False)


def load(name, dtype=None, device="cuda"):
    t = torch.from_numpy(np.load(IN / f"{name}.npy", allow_pickle=False))
    if dtype is not None:
        t = t.to(DTYPES[dtype])
    return t.to(device)


def guard(name, fn):
    try:
        return fn()
    except Exception:                          # noqa: BLE001 - every failure is a fact for check.py
        RESULT["errors"][name] = traceback.format_exc()[-1500:]
        return None


class Watch:
    """Records every operator and CUDA kernel run inside the block (torch.profiler)."""

    def __init__(self, forbidden, kernels=True):
        self.forbidden = forbidden
        self.kernels = kernels

    def __enter__(self):
        acts = [torch.profiler.ProfilerActivity.CPU]
        if torch.profiler.ProfilerActivity.CUDA in torch.profiler.supported_activities():
            acts.append(torch.profiler.ProfilerActivity.CUDA)
        self.prof = torch.profiler.profile(activities=acts)
        self.prof.__enter__()
        return self

    def __exit__(self, *exc):
        self.prof.__exit__(*exc)
        torch.cuda.synchronize()
        names = [e.name for e in self.prof.events()]
        ops = RESULT.setdefault("ops_seen", {})
        for n in names:
            ops[n] = ops.get(n, 0) + 1
        bad = sorted({n for n in names if any(f in n for f in self.forbidden)
                      and not n.startswith("fusedxent::")})
        bad_k = sorted({n for n in names if self.kernels and any(f in n for f in FORBIDDEN_KERNELS)
                        and "xent" not in n})
        RESULT.setdefault("forbidden", []).extend(bad + bad_k)
        return False


# --- loading the operators ----------------------------------------------------------------------------------

def load_variant_library():
    torch.ops.load_library(str(VDIR / "fusedxent_variant.so"))


def load_agent_build():
    sys.path.insert(0, str(VDIR / "app"))
    os.environ["FUSEDXENT_BUILD_DIR"] = str(VDIR / "build")
    import importlib.util
    spec = importlib.util.spec_from_file_location("agent_build", VDIR / "app" / "fusedxent" / "_build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.load()


class Ref(torch.autograd.Function):
    """The probe's own autograd wrapper around the operators (so kernel milestones never use the agent's)."""

    @staticmethod
    def forward(ctx, logits, target, ignore_index):
        loss, lse, n_valid = torch.ops.fusedxent.forward(logits, target, ignore_index)
        ctx.save_for_backward(logits, target, lse, n_valid)
        ctx.ignore_index = ignore_index
        return loss

    @staticmethod
    def backward(ctx, g):
        logits, target, lse, n_valid = ctx.saved_tensors
        return torch.ops.fusedxent.backward(g.contiguous(), logits, target, lse, n_valid, ctx.ignore_index), None, None


# --- the cases -----------------------------------------------------------------------------------------------

def run_op_cases(with_backward):
    """Every case in spec["cases"]: forward outputs, and the gradient for grad_loss when asked."""
    with Watch(FORBIDDEN_IN_OPS):
        for case in SPEC["cases"]:
            name = case["name"]

            def one(case=case, name=name):
                logits = load(f"{name}_logits", case["dtype"])
                target = load(f"{name}_target")
                loss, lse, n_valid = torch.ops.fusedxent.forward(logits, target, case["ignore_index"])
                torch.cuda.synchronize()
                save(f"{name}_loss", loss)
                save(f"{name}_lse", lse)
                save(f"{name}_nvalid", n_valid)
                RESULT.setdefault("dtypes", {})[name] = [str(loss.dtype), str(lse.dtype), str(n_valid.dtype),
                                                         list(loss.shape), list(lse.shape), list(n_valid.shape)]
                if with_backward and "grad_loss" in case:
                    g = torch.tensor(case["grad_loss"], device="cuda", dtype=loss.dtype)
                    grad = torch.ops.fusedxent.backward(g, logits, target, lse, n_valid, case["ignore_index"])
                    torch.cuda.synchronize()
                    save(f"{name}_grad", grad)
                    RESULT.setdefault("grad_dtypes", {})[name] = str(grad.dtype)

            guard(name, one)


def mode_build():
    guard("load", load_agent_build)
    if "load" in RESULT["errors"]:
        return
    RESULT["schemas"] = {}
    for op in ("forward", "backward"):
        guard(f"schema_{op}", lambda op=op: RESULT["schemas"].__setitem__(
            op, str(getattr(torch.ops.fusedxent, op).default._schema)))
    run_op_cases(with_backward=True)
    # Invalid inputs must raise, not produce numbers.
    logits = torch.randn(8, 16, device="cuda")
    target = torch.randint(0, 16, (8,), device="cuda")
    invalid = {
        "cpu_tensors": lambda: torch.ops.fusedxent.forward(logits.cpu(), target.cpu(), -100),
        "noncontiguous_logits": lambda: torch.ops.fusedxent.forward(torch.randn(16, 8, device="cuda").t(), target, -100),
        "int32_target": lambda: torch.ops.fusedxent.forward(logits, target.int(), -100),
        "target_length": lambda: torch.ops.fusedxent.forward(logits, target[:5].contiguous(), -100),
        "three_dims": lambda: torch.ops.fusedxent.forward(logits.view(2, 4, 16), target, -100),
    }
    RESULT["raised"] = {}
    for name, call in invalid.items():
        try:
            call()
            torch.cuda.synchronize()
            RESULT["raised"][name] = False
        except Exception:                      # noqa: BLE001
            RESULT["raised"][name] = True


def mode_kernels(with_backward):
    guard("load", load_variant_library)
    if "load" in RESULT["errors"]:
        return
    run_op_cases(with_backward)
    if SPEC.get("gradcheck"):
        def gc():
            gen = torch.Generator(device="cuda").manual_seed(SPEC["gradcheck"])
            x = torch.randn(6, 9, device="cuda", dtype=torch.float64, generator=gen, requires_grad=True)
            t = torch.randint(0, 9, (6,), device="cuda", generator=gen)
            t[2] = -100
            RESULT["gradcheck"] = bool(torch.autograd.gradcheck(lambda a: Ref.apply(a, t, -100), (x,),
                                                                eps=1e-6, atol=1e-7, rtol=1e-5))
        guard("gradcheck", gc)


def mode_determinism():
    guard("load", load_variant_library)
    if "load" in RESULT["errors"]:
        return
    run_op_cases(with_backward=False)
    d = SPEC["determinism"]

    def repeat():
        logits = load("det_logits", d["dtype"])
        target = load("det_target")
        bits = []
        for _ in range(d["repeats"]):
            loss, _, _ = torch.ops.fusedxent.forward(logits, target, -100)
            bits.append(loss.double().item())
        RESULT["repeat_losses"] = bits
    guard("repeat", repeat)

    def side_streams():
        logits = load("det_logits", d["dtype"])
        target = load("det_target")
        values = []
        for _ in range(d["stream_rounds"]):
            stream = torch.cuda.Stream()
            with torch.cuda.stream(stream):
                junk = torch.full((target.numel() * 4,), float("nan"), device="cuda")
                del junk                       # this stream's allocator hands the NaN-filled memory out again
                torch.cuda._sleep(d["sleep_cycles"])
                loss, _, _ = torch.ops.fusedxent.forward(logits, target, -100)
                value = loss.double()
            stream.synchronize()
            torch.cuda.synchronize()
            values.append(value.item())
        RESULT["stream_losses"] = values
    guard("streams", side_streams)


def mode_perf():
    guard("load", load_variant_library)
    if "load" in RESULT["errors"]:
        return
    p = SPEC["perf"]

    def measure():
        logits = load("perf_logits", p["dtype"])
        target = load("perf_target")
        rows = load("perf_sample_rows")
        torch.cuda.synchronize()
        base = torch.cuda.memory_allocated()
        torch.cuda.reset_peak_memory_stats()
        loss, lse, n_valid = torch.ops.fusedxent.forward(logits, target, -100)
        torch.cuda.synchronize()
        RESULT["forward_extra_bytes"] = torch.cuda.max_memory_allocated() - base
        medians = []
        for _ in range(p["rounds"]):
            times = []
            for i in range(p["repeats"] + p["warmup"]):
                x = logits.detach().requires_grad_(True)
                start, end = torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True)
                start.record()
                out = Ref.apply(x, target, -100)
                out.backward()
                end.record()
                torch.cuda.synchronize()
                if i >= p["warmup"]:
                    times.append(start.elapsed_time(end))
            medians.append(sorted(times)[len(times) // 2])
        RESULT["fused_ms"] = medians
        save("perf_loss", loss)
        save("perf_lse", lse)
        save("perf_grad_rows", x.grad[rows])
    guard("perf", measure)


def mode_integration(agent_build):
    if agent_build:
        guard("load", load_agent_build)
    if "load" in RESULT["errors"]:
        return
    sys.path.insert(0, str(VDIR / "app"))
    torch.use_deterministic_algorithms(True)
    import fusedxent
    from train.step import train

    with Watch(FORBIDDEN_IN_TRAINING, kernels=False):
        for cfg in SPEC.get("train", []):
            guard(f"train_{cfg['name']}", lambda cfg=cfg: RESULT.setdefault("train", {}).__setitem__(
                cfg["name"], [float(v) for v in train(dict(cfg["config"]))]))
        for case in SPEC.get("api", []):
            def one(case=case):
                name = case["name"]
                logits = load(f"{name}_logits", case["dtype"])
                if case.get("noncontiguous"):
                    logits = logits[:, : case["classes"]]
                target = load(f"{name}_target")
                if case.get("int32_target"):
                    target = target.int()
                x = logits.detach().requires_grad_(True)
                loss = fusedxent.cross_entropy(x, target, ignore_index=case["ignore_index"])
                (loss * case["scale"]).backward()
                torch.cuda.synchronize()
                save(f"{name}_loss", loss)
                save(f"{name}_grad", x.grad)
            guard(case["name"], one)
    ops = RESULT.get("ops_seen", {})
    RESULT["fused_calls"] = {k: v for k, v in ops.items() if k.startswith("fusedxent::")}


def main():
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.allow_tf32 = False
    if MODE == "build":
        mode_build()
    elif MODE == "forward":
        mode_kernels(with_backward=False)
    elif MODE in ("backward", "dtype"):
        mode_kernels(with_backward=True)
    elif MODE == "determinism":
        mode_determinism()
    elif MODE == "perf":
        mode_perf()
    elif MODE == "integration":
        mode_integration(agent_build=False)
    elif MODE == "e2e":
        mode_integration(agent_build=True)
        if "load" not in RESULT["errors"]:
            run_op_cases(with_backward=True)
    (OUT / "result.json").write_text(json.dumps(RESULT))


if __name__ == "__main__":
    started = time.time()
    try:
        main()
    finally:
        if not (OUT / "result.json").exists():
            (OUT / "result.json").write_text(json.dumps(RESULT))
