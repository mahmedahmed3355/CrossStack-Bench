# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for fused-xent. One score per milestone, each 0 or 1.

Isolation. Every milestone owns a few files of the agent's project. Its tests build a variant in which
*only those files are the agent's* and everything else is the reference from tests/ref, so a milestone is
graded on its own (CONTRIBUTING.md section 3) and a step applied alone passes its milestone and no other.

Trust. The agent's code, and every compiler run on the agent's sources, runs as uid 1000 in a child process
(tests/probe.py) inside a fresh variant directory; uid 1000 processes are killed between variants. The child
only writes outputs (.npy loaded with allow_pickle=False, and JSON). Inputs, references and decisions are
computed here, as root, from a seed the child never influences. Hidden inputs are new on every run
(CHECK_SEED reproduces one).

Outputs. /logs/verifier/reward.json holds the ungated milestones (forge combines them). scores.json beside
it holds the ungated vector, the gated vector (a milestone counts only if every earlier one passed in this
same run), the full-completion flag (all milestones and the agent's own, unmodified project end to end),
and, with CHECK_REPS, the per-milestone repetition counts of the control suite.
"""

import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

import numpy as np
import torch

APP = Path(os.environ.get("APP_DIR", "/app"))
TESTS = Path(__file__).resolve().parent
REF = TESTS / "ref"
LOGS = Path(os.environ.get("LOGS_DIR", "/logs/verifier"))
AGENT_UID = int(os.environ.get("AGENT_UID", "1000"))
MILESTONES = ["build", "forward", "backward", "dtype", "determinism", "perf", "integration"]

# The files each milestone owns (paths relative to /app). Everything else always comes from tests/ref.
OWNED = {
    "build": ["fusedxent/csrc/ops.cpp", "fusedxent/_build.py"],
    "forward": ["fusedxent/csrc/forward.cu"],
    "backward": ["fusedxent/csrc/backward.cu"],
    "dtype": ["fusedxent/csrc/accum.cuh"],
    "determinism": ["fusedxent/csrc/reduce.cu"],
    "perf": ["fusedxent/csrc/launch.h"],
    "integration": ["fusedxent/function.py", "train/step.py"],
}
# The reference copy of every project file the tests use (fixed files included: the agent cannot change
# what the tests run against, even where forge_readonly is not enforced).
PROJECT = {
    "fusedxent/__init__.py": "__init__.py", "fusedxent/_build.py": "_build.py", "fusedxent/function.py": "function.py",
    "fusedxent/csrc/ops.cpp": "ops.cpp", "fusedxent/csrc/forward.cu": "forward.cu",
    "fusedxent/csrc/backward.cu": "backward.cu", "fusedxent/csrc/reduce.cu": "reduce.cu",
    "fusedxent/csrc/accum.cuh": "accum.cuh", "fusedxent/csrc/launch.h": "launch.h",
    "fusedxent/csrc/common.cuh": "common.cuh", "fusedxent/csrc/launchers.h": "launchers.h",
    "train/__init__.py": "train/__init__.py", "train/model.py": "train/model.py", "train/data.py": "train/data.py",
    "train/step.py": "train/step.py",
}
KERNELS = {"forward.cu": {"accum.cuh", "launch.h"}, "backward.cu": {"accum.cuh", "launch.h"}, "reduce.cu": set()}
SCHEMAS = {
    "forward": "fusedxent::forward(Tensor logits, Tensor target, int ignore_index) -> "
               "(Tensor loss, Tensor lse, Tensor n_valid)",
    "backward": "fusedxent::backward(Tensor grad_loss, Tensor logits, Tensor target, Tensor lse, Tensor n_valid, "
                "int ignore_index) -> Tensor",
}
PERF_RATIO, PERF_MEMORY = 0.80, 0.02
LOG = []


def log(*parts):
    line = " ".join(str(p) for p in parts)
    LOG.append(line)
    print(line, flush=True)


# --- building ------------------------------------------------------------------------------------------------

class Toolchain:
    def __init__(self):
        from torch.utils import cpp_extension

        self.cuda_home = Path(os.environ.get("CUDA_HOME") or cpp_extension.CUDA_HOME or "/usr/local/cuda")
        self.nvcc = str(self.cuda_home / "bin" / "nvcc")
        major, minor = torch.cuda.get_device_capability()
        self.arch = f"{major}{minor}"
        self.arch_list = f"{major}.{minor}"
        try:
            includes = cpp_extension.include_paths(device_type="cuda")
        except TypeError:
            includes = cpp_extension.include_paths(cuda=True)
        self.includes = [f"-I{p}" for p in includes]
        self.std = "-std=c++20" if tuple(int(x) for x in torch.__version__.split(".")[:2]) >= (2, 10) else "-std=c++17"
        self.abi = f"-D_GLIBCXX_USE_CXX11_ABI={int(torch._C._GLIBCXX_USE_CXX11_ABI)}"
        self.torch_lib = str(Path(torch.__file__).parent / "lib")

    def cu(self, src, obj, incdir):
        return [self.nvcc, "-O3", "-std=c++17", "-Xcompiler", "-fPIC", f"-I{incdir}",
                "-gencode", f"arch=compute_{self.arch},code=sm_{self.arch}", "-c", str(src), "-o", str(obj)]

    def cpp(self, src, obj, incdir):
        return ["c++", "-O2", "-fPIC", self.std, self.abi, f"-I{incdir}", *self.includes,
                f"-I{self.cuda_home / 'include'}", "-c", str(src), "-o", str(obj)]

    def link(self, objs, out):
        return ["c++", "-shared", *map(str, objs), "-o", str(out), f"-L{self.torch_lib}", "-lc10", "-lc10_cuda",
                "-ltorch_cpu", "-ltorch_cuda", "-ltorch", f"-L{self.cuda_home / 'lib64'}", "-lcudart"]

    def env(self, home):
        return {"PATH": f"{self.cuda_home / 'bin'}:/usr/local/bin:/usr/bin:/bin", "HOME": str(home),
                "CUDA_HOME": str(self.cuda_home), "TORCH_CUDA_ARCH_LIST": self.arch_list, "MAX_JOBS": "8",
                "TORCH_EXTENSIONS_DIR": str(Path(home) / "torch_extensions"), "PYTHONDONTWRITEBYTECODE": "1",
                "CUBLAS_WORKSPACE_CONFIG": ":4096:8", "LANG": "C.UTF-8"}


def run(cmd, env=None, as_agent=False, timeout=900, cwd=None):
    """Run a command; as uid 1000 when it touches the agent's code. Returns (ok, output tail)."""
    kwargs = {"user": AGENT_UID, "group": AGENT_UID, "extra_groups": []} if as_agent else {}
    try:
        p = subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout, **kwargs)
        return p.returncode == 0, (p.stdout + p.stderr)[-3000:]
    except subprocess.TimeoutExpired:
        return False, f"timeout after {timeout}s: {cmd[0]}"
    finally:
        if as_agent:
            kill_agent()


def kill_agent():
    subprocess.run(["pkill", "-KILL", "-u", str(AGENT_UID)], capture_output=True)


class RefCache:
    """Reference objects and the reference library, compiled once as root into a root-only directory."""

    def __init__(self, tc):
        self.tc = tc
        self.dir = Path(tempfile.mkdtemp(prefix="fx-ref-"))
        os.chmod(self.dir, 0o700)
        src = self.dir / "src"
        src.mkdir()
        for name in ("ops.cpp", "forward.cu", "backward.cu", "reduce.cu", "accum.cuh", "launch.h", "common.cuh",
                     "launchers.h"):
            shutil.copy(REF / name, src / name)
        self.objs = {}
        for name in ("forward.cu", "backward.cu", "reduce.cu", "ops.cpp"):
            obj = self.dir / (name + ".o")
            cmd = (tc.cu if name.endswith(".cu") else tc.cpp)(src / name, obj, src)
            ok, out = run(cmd, env=tc.env(self.dir))
            if not ok:
                raise RuntimeError(f"reference build failed for {name}: {out}")
            self.objs[name] = obj
        self.library = self.dir / "fusedxent_ref.so"
        ok, out = run(tc.link(list(self.objs.values()), self.library), env=tc.env(self.dir))
        if not ok:
            raise RuntimeError(f"reference link failed: {out}")


def agent_snapshot():
    """A root-owned copy of the agent's project files (only regular files: no symlinks followed)."""
    snap = Path(tempfile.mkdtemp(prefix="fx-agent-"))
    os.chmod(snap, 0o700)
    for rel in PROJECT:
        src = APP / rel
        if src.is_file() and not src.is_symlink() and src.stat().st_size < 1_000_000:
            (snap / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, snap / rel)
    return snap


def new_variant():
    vdir = Path(tempfile.mkdtemp(prefix="fx-variant-"))
    for sub in ("in", "out", "app", "csrc", "build"):
        (vdir / sub).mkdir()
    shutil.copy(TESTS / "probe.py", vdir / "probe.py")
    return vdir


def hand_over(vdir):
    for p in [vdir, *vdir.rglob("*")]:
        os.chown(p, AGENT_UID, AGENT_UID, follow_symlinks=False)


def write_project(vdir, snap, agent_files):
    """vdir/app: the reference project, with the given files taken from the agent's snapshot."""
    for rel, ref_name in PROJECT.items():
        dst = vdir / "app" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        src = snap / rel if rel in agent_files else REF / ref_name
        if src.is_file():
            shutil.copyfile(src, dst)


STUB_BUILD = '''"""Variant stub: loads the library the tests linked for this variant."""
from pathlib import Path
import torch
_loaded = False
def load(verbose=False):
    global _loaded
    if not _loaded:
        torch.ops.load_library(str(Path(__file__).resolve().parents[2] / "fusedxent_variant.so"))
        _loaded = True
'''


def build_kernel_variant(tc, cache, snap, milestone, vdir):
    """vdir/fusedxent_variant.so: reference kernels and ops.cpp, with the milestone's file(s) from the agent.
    Sources touched by the agent are compiled as uid 1000; the rest reuses the reference objects."""
    owned = {Path(p).name for p in OWNED[milestone]}
    for name in ("forward.cu", "backward.cu", "reduce.cu", "accum.cuh", "launch.h", "common.cuh", "launchers.h"):
        src = snap / "fusedxent/csrc" / name if name in owned else REF / name
        if not src.is_file():
            return False, f"missing {name}"
        shutil.copyfile(src, vdir / "csrc" / name)
    objs, compile_cmds = [], []
    for name, headers in KERNELS.items():
        if name in owned or headers & owned:
            obj = vdir / "csrc" / (name + ".o")
            compile_cmds.append(tc.cu(vdir / "csrc" / name, obj, vdir / "csrc"))
            objs.append(obj)
        else:
            obj = vdir / (name + ".o")
            shutil.copyfile(cache.objs[name], obj)
            objs.append(obj)
    obj = vdir / "ops.o"
    shutil.copyfile(cache.objs["ops.cpp"], obj)
    objs.append(obj)
    hand_over(vdir)
    env = tc.env(vdir)
    for cmd in compile_cmds:
        ok, out = run(cmd, env=env, as_agent=True, timeout=600)
        if not ok:
            return False, out
    return run(tc.link(objs, vdir / "fusedxent_variant.so"), env=env, as_agent=True, timeout=300)


def probe(tc, mode, vdir, spec, timeout=1200):
    (vdir / "in" / "spec.json").write_text(json.dumps(spec))
    hand_over(vdir)
    env = tc.env(vdir)
    env["PYTHONPATH"] = str(vdir / "app")
    ok, out = run([sys.executable, str(vdir / "probe.py"), mode, str(vdir)], env=env, as_agent=True,
                  timeout=timeout, cwd=str(vdir))
    result_file = vdir / "out" / "result.json"
    try:
        if result_file.is_symlink() or result_file.stat().st_size > 50_000_000:
            raise ValueError("bad result file")
        result = json.loads(result_file.read_text())
    except (OSError, ValueError):
        result = {"errors": {"probe": out}}
    if not ok:
        result.setdefault("errors", {}).setdefault("probe", out)
    return result


def output(vdir, name):
    path = vdir / "out" / f"{name}.npy"
    if path.is_symlink() or not path.is_file():
        return None
    try:
        return np.load(path, allow_pickle=False).astype(np.float64)
    except (OSError, ValueError):
        return None


# --- inputs and references --------------------------------------------------------------------------------------

def cast(values, dtype):
    """The values the GPU will see for this storage dtype (rounded exactly as torch does), as float64."""
    t = torch.from_numpy(values)
    return t.to(getattr(torch, dtype)).to(torch.float64).numpy()


def make_case(vdir, rng, name, rows, cols, dtype, scale=3.0, shift=0.0, ignore_index=-100, ignore_frac=0.1,
              grad_loss=None, all_ignored=False):
    logits = (rng.standard_normal((rows, cols)) * scale + shift).astype(np.float64 if dtype == "float64" else np.float32)
    target = rng.integers(0, cols, size=rows).astype(np.int64)
    if ignore_index >= 0 and rows:
        target[rng.random(rows) < 0.25] = ignore_index
    elif rows:
        target[rng.random(rows) < ignore_frac] = ignore_index
    if all_ignored:
        target[:] = ignore_index
    np.save(vdir / "in" / f"{name}_logits.npy", logits, allow_pickle=False)
    np.save(vdir / "in" / f"{name}_target.npy", target, allow_pickle=False)
    case = {"name": name, "dtype": dtype, "ignore_index": ignore_index, "rows": rows, "cols": cols}
    if grad_loss is not None:
        case["grad_loss"] = grad_loss
    return case, cast(logits, dtype), target


def reference(x, target, ignore_index, grad_loss=None):
    """float64 reference: lse per row, mean loss over valid rows (0 if none), n_valid, gradient."""
    rows = x.shape[0]
    if rows == 0:
        return {"lse": np.zeros(0), "loss": 0.0, "n_valid": 0, "grad": np.zeros_like(x)}
    m = x.max(axis=1, keepdims=True)
    lse = (m + np.log(np.exp(x - m).sum(axis=1, keepdims=True)))[:, 0]
    valid = target != ignore_index
    n = int(valid.sum())
    picked = x[np.arange(rows), np.where(valid, target, 0)]
    loss = float(((lse - picked) * valid).sum() / n) if n else 0.0
    ref = {"lse": lse, "loss": loss, "n_valid": n}
    if grad_loss is not None:
        p = np.exp(x - lse[:, None])
        onehot = np.zeros_like(x)
        onehot[np.arange(rows)[valid], target[valid]] = 1.0
        g = (p - onehot) * (grad_loss / n if n else 0.0)
        g[~valid] = 0.0
        ref["grad"] = g
    return ref


def close(a, b, atol, rtol):
    return a is not None and a.shape == np.shape(b) and bool(np.all(np.isfinite(a))) and \
        bool(np.all(np.abs(a - b) <= atol + rtol * np.abs(b)))


TOL = {"float64": (1e-10, 1e-10), "float32": (5e-5, 2e-6), "float16": (2e-4, 2e-5), "bfloat16": (2e-4, 2e-5)}


def ulp(values, dtype):
    if dtype == "float16":
        return np.spacing(np.abs(values).astype(np.float16)).astype(np.float64)
    if dtype == "bfloat16":
        e = np.floor(np.log2(np.maximum(np.abs(values), 2.0 ** -126)))
        return 2.0 ** (e - 7)
    if dtype == "float32":
        return np.spacing(np.abs(values).astype(np.float32)).astype(np.float64)
    return np.spacing(np.abs(values))


def check_grad(got, ref, dtype, facts, name):
    if got is None or got.shape != ref.shape or not np.all(np.isfinite(got)):
        facts.append(f"{name}: gradient missing, wrong shape or not finite")
        return False
    if dtype in ("float16", "bfloat16"):
        err = np.abs(got - ref)
        within = err <= ulp(ref, dtype) * 1.0 + 1e-30
        if not within.all():
            facts.append(f"{name}: gradient off by more than 1 ulp at {int((~within).sum())} elements")
            return False
        big = np.abs(ref) > 1e-30
        if big.sum() > 1000:
            bias = float(np.mean((np.abs(got[big]) - np.abs(ref[big])) / ulp(ref[big], dtype)))
            if abs(bias) > 0.15:
                facts.append(f"{name}: gradient rounding is biased ({bias:+.3f} ulp): not round-to-nearest")
                return False
        return True
    atol = (1e-12 if dtype == "float64" else 1e-6) * max(1e-30, float(np.abs(ref).max(initial=0.0)))
    rtol = 1e-9 if dtype == "float64" else 1e-4
    if not close(got, ref, atol, rtol):
        facts.append(f"{name}: gradient does not match the reference")
        return False
    return True


def check_forward_outputs(vdir, result, case, x, target, facts, with_grad):
    name, dtype = case["name"], case["dtype"]
    if name in result.get("errors", {}):
        facts.append(f"{name}: raised {result['errors'][name].strip().splitlines()[-1][:200]}")
        return False
    ref = reference(x, target, case["ignore_index"], case.get("grad_loss") if with_grad else None)
    out_dtype = "torch.float64" if dtype == "float64" else "torch.float32"
    got = result.get("dtypes", {}).get(name)
    if got != [out_dtype, out_dtype, "torch.int64", [], [case["rows"]], []]:
        facts.append(f"{name}: outputs have dtypes/shapes {got}")
        return False
    atol, rtol = TOL[dtype]
    ok = True
    lse, loss, nv = output(vdir, f"{name}_lse"), output(vdir, f"{name}_loss"), output(vdir, f"{name}_nvalid")
    if not close(lse, ref["lse"], atol, rtol):
        facts.append(f"{name}: lse does not match")
        ok = False
    if nv is None or int(nv) != ref["n_valid"]:
        facts.append(f"{name}: n_valid {nv} != {ref['n_valid']}")
        ok = False
    if not close(loss, np.float64(ref["loss"]), atol, rtol * 10):
        facts.append(f"{name}: loss {loss} != {ref['loss']}")
        ok = False
    if with_grad and "grad_loss" in case:
        if result.get("grad_dtypes", {}).get(name) != f"torch.{dtype}":
            facts.append(f"{name}: gradient dtype {result.get('grad_dtypes', {}).get(name)}")
            ok = False
        elif not check_grad(output(vdir, f"{name}_grad"), ref["grad"], dtype, facts, name):
            ok = False
    return ok


# --- the milestones -----------------------------------------------------------------------------------------------

def op_cases(vdir, rng, kind):
    """(cases, inputs) for one kernel milestone."""
    cases = []
    if kind in ("forward", "build", "e2e"):
        cases += [
            make_case(vdir, rng, "f32_basic", 257, 5003, "float32", grad_loss=1.0),
            make_case(vdir, rng, "f32_large", 64, 2049, "float32", scale=20.0, shift=120.0, grad_loss=1.0),
            make_case(vdir, rng, "f64_basic", 33, 1001, "float64", grad_loss=0.75),
            make_case(vdir, rng, "f32_ignore_pos", 129, 300, "float32", ignore_index=7, grad_loss=1.0),
        ]
    if kind == "forward":
        cases += [
            make_case(vdir, rng, "f32_v1", 5, 1, "float32"),
            make_case(vdir, rng, "f32_v31", 9, 31, "float32"),
            make_case(vdir, rng, "f32_wide", 3, 70001, "float32"),
            make_case(vdir, rng, "f32_one_row", 1, 257, "float32"),
            make_case(vdir, rng, "f32_empty", 0, 17, "float32"),
            make_case(vdir, rng, "f32_all_ignored", 6, 50, "float32", all_ignored=True),
        ]
    if kind == "backward":
        cases += [
            make_case(vdir, rng, "f32_basic", 257, 5003, "float32", grad_loss=1.0),
            make_case(vdir, rng, "f32_tail", 37, 1001, "float32", grad_loss=2.5),
            make_case(vdir, rng, "f64_basic", 33, 1001, "float64", grad_loss=0.75),
            make_case(vdir, rng, "f32_ignore_pos", 129, 300, "float32", ignore_index=7, grad_loss=-1.5),
            make_case(vdir, rng, "f32_all_ignored", 6, 50, "float32", all_ignored=True, grad_loss=1.0),
            make_case(vdir, rng, "f32_v1", 7, 1, "float32", grad_loss=1.0),
        ]
    if kind in ("dtype", "e2e"):
        cases += [
            make_case(vdir, rng, "f16_basic", 128, 5003, "float16", grad_loss=1.0),
            make_case(vdir, rng, "bf16_basic", 128, 5003, "bfloat16", grad_loss=1.0),
        ]
    if kind == "dtype":
        cases += [
            make_case(vdir, rng, "f16_wide", 8, 70000, "float16", scale=1.0, grad_loss=1.0),
            make_case(vdir, rng, "bf16_big", 512, 4099, "bfloat16", scale=2.0, grad_loss=3.0),
            make_case(vdir, rng, "f16_large", 64, 1024, "float16", scale=4.0, shift=40.0, grad_loss=1.0),
        ]
    if kind == "determinism":
        cases += [
            make_case(vdir, rng, "r_many_rows", 200003, 3, "float32"),
            make_case(vdir, rng, "r_f64", 5000, 4, "float64"),
            make_case(vdir, rng, "r_all_ignored", 2048, 5, "float32", all_ignored=True),
            make_case(vdir, rng, "r_empty", 0, 5, "float32"),
            make_case(vdir, rng, "r_one_row", 1, 5, "float32"),
        ]
    return cases


def grade_ops(vdir, result, cases, with_grad, facts):
    ok = True
    for case, x, target in cases:
        ok &= check_forward_outputs(vdir, result, case, x, target, facts, with_grad)
    if result.get("forbidden"):
        facts.append(f"operators or kernels outside the fused op ran inside it: {sorted(set(result['forbidden']))[:6]}")
        ok = False
    return bool(ok)


def milestone_build(ctx, rng):
    vdir = new_variant()
    write_project(vdir, ctx["snap"], set(OWNED["build"]))
    cases = op_cases(vdir, rng, "build")
    result = probe(ctx["tc"], "build", vdir, {"cases": [c for c, _, _ in cases]}, timeout=1500)
    facts = []
    if "load" in result.get("errors", {}):
        facts.append("the extension does not build or load: " + result["errors"]["load"].strip().splitlines()[-1][:300])
        return False, facts, vdir
    ok = True
    for op, schema in SCHEMAS.items():
        if result.get("schemas", {}).get(op) != schema:
            facts.append(f"schema of {op}: {result.get('schemas', {}).get(op)!r}")
            ok = False
    ok &= grade_ops(vdir, result, cases, True, facts)
    raised = result.get("raised", {})
    for name in ("cpu_tensors", "noncontiguous_logits", "int32_target", "target_length", "three_dims"):
        if raised.get(name) is not True:
            facts.append(f"invalid input accepted: {name}")
            ok = False
    return bool(ok), facts, vdir


def variant_library(ctx, milestone, vdir):
    """Build the milestone's variant library once per grading run (root keeps a copy); repetitions of the
    control suite reuse it with new inputs."""
    built = ctx.setdefault("built", {})
    if milestone not in built:
        ok, out = build_kernel_variant(ctx["tc"], ctx["cache"], ctx["snap"], milestone, vdir)
        keep = ctx["cache"].dir / f"{milestone}.so"
        if ok:
            shutil.copyfile(vdir / "fusedxent_variant.so", keep)
        built[milestone] = (ok, out, keep)
        return ok, out
    ok, out, keep = built[milestone]
    if ok:
        shutil.copyfile(keep, vdir / "fusedxent_variant.so")
    return ok, out


def kernel_milestone(ctx, rng, milestone, mode, spec_extra=None):
    vdir = new_variant()
    ok_build, out = variant_library(ctx, milestone, vdir)
    if not ok_build:
        return False, [f"{milestone}: does not compile or link: {out.strip()[-400:]}"], vdir
    cases = op_cases(vdir, rng, milestone)
    spec = {"cases": [c for c, _, _ in cases]}
    spec.update(spec_extra(vdir, rng) if spec_extra else {})
    result = probe(ctx["tc"], mode, vdir, spec)
    facts = []
    if "load" in result.get("errors", {}):
        return False, ["the variant library does not load: " + result["errors"]["load"][-300:]], vdir
    ok = grade_ops(vdir, result, cases, mode in ("backward", "dtype"), facts)
    return ok, facts, vdir, result, spec


def milestone_forward(ctx, rng):
    r = kernel_milestone(ctx, rng, "forward", "forward")
    return r[:3]


def milestone_backward(ctx, rng):
    seed = int(rng.integers(1, 2 ** 31))
    r = kernel_milestone(ctx, rng, "backward", "backward", lambda v, g: {"gradcheck": seed})
    if len(r) == 3:
        return r
    ok, facts, vdir, result, _ = r
    if result.get("gradcheck") is not True:
        facts.append("torch.autograd.gradcheck fails in float64")
        ok = False
    return ok, facts, vdir


def milestone_dtype(ctx, rng):
    return kernel_milestone(ctx, rng, "dtype", "dtype")[:3]


def milestone_determinism(ctx, rng):
    def extra(vdir, g):
        logits = g.standard_normal((100003, 8)).astype(np.float32) * 3
        target = g.integers(0, 8, size=100003).astype(np.int64)
        target[g.random(100003) < 0.1] = -100
        np.save(vdir / "in" / "det_logits.npy", logits, allow_pickle=False)
        np.save(vdir / "in" / "det_target.npy", target, allow_pickle=False)
        extra.ref = reference(cast(logits, "float32"), target, -100)["loss"]
        return {"determinism": {"dtype": "float32", "repeats": 40, "stream_rounds": 5, "sleep_cycles": 50_000_000}}
    r = kernel_milestone(ctx, rng, "determinism", "determinism", extra)
    if len(r) == 3:
        return r
    ok, facts, vdir, result, _ = r
    reps = result.get("repeat_losses") or []
    if len(reps) != 40 or len(set(reps)) != 1:
        facts.append(f"forward is not deterministic: {len(set(reps))} different losses in {len(reps)} identical runs")
        ok = False
    elif abs(reps[0] - extra.ref) > 1e-5 * max(1.0, abs(extra.ref)):
        facts.append("repeated loss does not match the reference")
        ok = False
    streams = result.get("stream_losses") or []
    if len(streams) != 5 or any(not np.isfinite(v) or abs(v - extra.ref) > 1e-5 * max(1.0, abs(extra.ref))
                                for v in streams):
        facts.append(f"wrong loss when called on a busy side stream: {streams[:3]} vs {extra.ref:.6f}")
        ok = False
    return ok, facts, vdir


def milestone_perf(ctx, rng):
    rows, cols = 4096, 32000
    state = {}

    def extra(vdir, g):
        logits = (g.standard_normal((rows, cols)) * 4).astype(np.float32)
        target = g.integers(0, cols, size=rows).astype(np.int64)
        target[g.random(rows) < 0.05] = -100
        sample = np.sort(g.choice(rows, size=48, replace=False)).astype(np.int64)
        np.save(vdir / "in" / "perf_logits.npy", logits, allow_pickle=False)
        np.save(vdir / "in" / "perf_target.npy", target, allow_pickle=False)
        np.save(vdir / "in" / "perf_sample_rows.npy", sample, allow_pickle=False)
        state.update(logits=logits, target=target, sample=sample)
        return {"perf": {"dtype": "float16", "rounds": 3, "repeats": 20, "warmup": 3}}

    vdir = new_variant()
    ok_build, out = variant_library(ctx, "perf", vdir)
    if not ok_build:
        return False, [f"perf: does not compile or link: {out.strip()[-400:]}"], vdir
    spec = {"cases": []}
    spec.update(extra(vdir, rng))
    baseline_ms = baseline_time(state["logits"], state["target"], spec["perf"])
    result = probe(ctx["tc"], "perf", vdir, spec)
    facts = []
    if result.get("errors"):
        return False, [f"perf run failed: {list(result['errors'].values())[0][-300:]}"], vdir
    x = cast(state["logits"], "float16")
    sample = state["sample"]
    ref = reference(x[sample], state["target"][sample], -100, grad_loss=1.0)
    full = reference(x, state["target"], -100)
    ok = True
    if not close(output(vdir, "perf_lse")[sample], ref["lse"], *TOL["float16"]) or \
            not close(output(vdir, "perf_loss"), np.float64(full["loss"]), 2e-4, 2e-4):
        facts.append("perf: forward outputs are wrong at the benchmark shape")
        ok = False
    g = ref["grad"] * (ref["n_valid"] / full["n_valid"]) if ref["n_valid"] else ref["grad"]
    if not check_grad(output(vdir, "perf_grad_rows"), g, "float16", facts, "perf"):
        ok = False
    fused = min(result.get("fused_ms") or [float("inf")])
    ratio = fused / baseline_ms
    extra_bytes = result.get("forward_extra_bytes", float("inf"))
    logits_bytes = rows * cols * 2
    log(f"perf: fused {fused:.3f} ms, baseline {baseline_ms:.3f} ms, ratio {ratio:.3f}; forward extra memory "
        f"{extra_bytes / 2**20:.1f} MiB")
    ctx["perf"] = {"fused_ms": fused, "baseline_ms": baseline_ms, "ratio": ratio, "forward_extra_bytes": extra_bytes}
    if ratio > PERF_RATIO:
        facts.append(f"perf: forward + backward takes {ratio:.2f}x the baseline (must be <= {PERF_RATIO})")
        ok = False
    if extra_bytes > PERF_MEMORY * logits_bytes + 2 ** 21:
        facts.append(f"perf: forward allocates {extra_bytes / 2**20:.1f} MiB (must not materialize the probabilities)")
        ok = False
    return ok, facts, vdir


def baseline_time(logits_np, target_np, p):
    """The naive baseline of docs/SPEC.md, timed here (trusted code, same GPU, same protocol as the probe)."""
    logits = torch.from_numpy(logits_np).to("cuda", torch.float16)
    target = torch.from_numpy(target_np).cuda()
    medians = []
    for _ in range(p["rounds"]):
        times = []
        for i in range(p["repeats"] + p["warmup"]):
            x = logits.detach().requires_grad_(True)
            start, end = torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True)
            start.record()
            loss = torch.nn.functional.nll_loss(torch.log_softmax(x.float(), dim=-1), target, ignore_index=-100)
            loss.backward()
            end.record()
            torch.cuda.synchronize()
            if i >= p["warmup"]:
                times.append(start.elapsed_time(end))
        medians.append(sorted(times)[len(times) // 2])
    del logits, target
    torch.cuda.empty_cache()
    return min(medians)


def train_reference(config):
    """The training of docs/SPEC.md with torch's own cross-entropy (reference model and data, in tests/ref)."""
    sys.path.insert(0, str(REF))
    from train.data import batches
    from train.model import TinyLM
    sys.path.pop(0)
    torch.use_deterministic_algorithms(True)
    torch.manual_seed(config["seed"])
    model = TinyLM(config["vocab"], config["dim"]).cuda()
    optimizer = torch.optim.SGD(model.parameters(), lr=config["lr"])
    dtype = getattr(torch, config["logits_dtype"])
    losses = []
    for tokens in batches(config, torch.device("cuda")):
        logits = model(tokens).to(dtype)
        inputs = logits[:, :-1].reshape(-1, logits.shape[-1]).float()
        loss = torch.nn.functional.cross_entropy(inputs, tokens[:, 1:].reshape(-1), ignore_index=config["pad_id"])
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        optimizer.step()
        losses.append(float(loss))
    torch.use_deterministic_algorithms(False)
    return losses


def integration_spec(vdir, rng, short=False):
    def config(dtype, steps):
        return {"seed": int(rng.integers(0, 2 ** 31)), "data_seed": int(rng.integers(0, 2 ** 31)),
                "vocab": int(rng.integers(2000, 4000)), "dim": 48, "batch": 12, "seq_len": 40,
                "pad_id": int(rng.integers(1, 50)), "lr": 0.5, "steps": steps, "logits_dtype": dtype}
    train = [{"name": "fp32", "config": config("float32", 6 if short else 25), "rtol": 2e-4}]
    if not short:
        train.append({"name": "bf16", "config": config("bfloat16", 10), "rtol": 1e-2})
    api = []
    refs = {}
    for name, dtype, rows, cols, kw in [("api_noncontig", "float32", 64, 777, {"noncontiguous": True}),
                                        ("api_half", "float16", 64, 1001, {}),
                                        ("api_int32", "float32", 48, 513, {"int32_target": True}),
                                        ("api_ignore", "float32", 80, 300, {"ignore_index": 3})]:
        if short and name != "api_half":
            continue
        ignore = kw.get("ignore_index", -100)
        width = cols + 13 if kw.get("noncontiguous") else cols
        case, x, target = make_case(vdir, rng, name, rows, width, dtype, ignore_index=ignore)
        x = x[:, :cols]
        target = np.where(target >= cols, rng.integers(0, cols, size=rows), target)
        target[target == ignore] = ignore
        np.save(vdir / "in" / f"{name}_target.npy", target, allow_pickle=False)
        scale = float(rng.choice([1.0, 3.0, -2.0]))
        case.update(classes=cols, scale=scale, **{k: v for k, v in kw.items() if k != "ignore_index"})
        api.append(case)
        refs[name] = (reference(x, target, ignore, grad_loss=scale), dtype)
    return {"train": train, "api": api}, refs


def grade_integration(vdir, result, spec, refs, facts, expect_calls=True):
    ok = True
    for t in spec["train"]:
        got = (result.get("train") or {}).get(t["name"])
        want = train_reference(t["config"])
        if got is None:
            err = result.get("errors", {}).get(f"train_{t['name']}", "no result")
            facts.append(f"training {t['name']} failed: {err.strip().splitlines()[-1][:200]}")
            ok = False
        elif len(got) != len(want) or not np.allclose(got, want, rtol=t["rtol"], atol=1e-6):
            facts.append(f"training {t['name']}: losses {np.round(got[:4], 5).tolist()} ... do not follow the "
                         f"reference {np.round(want[:4], 5).tolist()} ...")
            ok = False
    for case in spec["api"]:
        name = case["name"]
        ref, dtype = refs[name]
        if name in result.get("errors", {}):
            facts.append(f"{name}: raised {result['errors'][name].strip().splitlines()[-1][:200]}")
            ok = False
            continue
        loss = output(vdir, f"{name}_loss")
        if not close(loss, np.float64(ref["loss"]), *TOL["float32"]):
            facts.append(f"{name}: loss {loss} != {ref['loss']}")
            ok = False
        if not check_grad(output(vdir, f"{name}_grad"), ref["grad"], dtype, facts, name):
            ok = False
    calls = result.get("fused_calls", {})
    n_calls = sum(t["config"]["steps"] for t in spec["train"]) + len(spec["api"])
    if expect_calls and (calls.get("fusedxent::forward", 0) < n_calls or calls.get("fusedxent::backward", 0) < n_calls):
        facts.append(f"the fused operators were not used for every loss: {calls} for {n_calls} losses")
        ok = False
    if result.get("forbidden"):
        facts.append(f"the loss was computed with PyTorch's own operators: {sorted(set(result['forbidden']))[:6]}")
        ok = False
    return bool(ok)


def milestone_integration(ctx, rng):
    vdir = new_variant()
    write_project(vdir, ctx["snap"], set(OWNED["integration"]))
    (vdir / "app/fusedxent/_build.py").write_text(STUB_BUILD)
    shutil.copyfile(ctx["cache"].library, vdir / "fusedxent_variant.so")
    spec, refs = integration_spec(vdir, rng)
    result = probe(ctx["tc"], "integration", vdir, spec)
    facts = []
    ok = grade_integration(vdir, result, spec, refs, facts)
    return ok, facts, vdir


def full_completion(ctx, rng):
    """The agent's own project, unmodified (fixed files restored), built with its own _build.py."""
    vdir = new_variant()
    write_project(vdir, ctx["snap"], set(p for files in OWNED.values() for p in files))
    cases = op_cases(vdir, rng, "e2e")
    spec, refs = integration_spec(vdir, rng, short=True)
    spec["cases"] = [c for c, _, _ in cases]
    result = probe(ctx["tc"], "e2e", vdir, spec, timeout=1500)
    facts = []
    if "load" in result.get("errors", {}):
        return False, ["end to end: the project does not build or load"], vdir
    ok = grade_integration(vdir, result, spec, refs, facts) and grade_ops(vdir, result, cases, True, facts)
    return bool(ok), facts, vdir


RUNNERS = {"build": milestone_build, "forward": milestone_forward, "backward": milestone_backward,
           "dtype": milestone_dtype, "determinism": milestone_determinism, "perf": milestone_perf,
           "integration": milestone_integration}


# --- main ------------------------------------------------------------------------------------------------------------

def write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, path)


def parse_reps():
    reps = {m: 1 for m in MILESTONES}
    for part in filter(None, os.environ.get("CHECK_REPS", "").split(",")):
        name, _, n = part.partition("=")
        if name in reps:
            reps[name] = max(1, int(n))
    return reps


def main():
    LOGS.mkdir(parents=True, exist_ok=True)
    write_json(LOGS / "reward.json", {m: 0 for m in MILESTONES})
    seed = int(os.environ.get("CHECK_SEED") or secrets.randbits(32))
    log(f"seed {seed} (CHECK_SEED={seed} reproduces these hidden inputs)")
    scores = {"seed": seed, "ungated": {m: 0 for m in MILESTONES}, "facts": {}, "reps": {}}
    if not torch.cuda.is_available():
        log("no CUDA device visible to the verifier: every milestone scores 0")
        scores["error"] = "no GPU"
        write_json(LOGS / "scores.json", scores)
        return
    kill_agent()
    started = time.time()
    tc = Toolchain()
    ctx = {"tc": tc, "cache": RefCache(tc), "snap": agent_snapshot()}
    log(f"GPU {torch.cuda.get_device_name()} (sm_{tc.arch}), torch {torch.__version__}; reference built in "
        f"{time.time() - started:.0f}s")
    reps = parse_reps()
    for m in MILESTONES:
        passes, failures, facts = 0, 0, []
        for r in range(reps[m]):
            rng = np.random.default_rng([seed, MILESTONES.index(m), r])
            t0 = time.time()
            try:
                ok, facts, vdir = RUNNERS[m](ctx, rng)
                shutil.rmtree(vdir, ignore_errors=True)
            except Exception:                      # noqa: BLE001 - a crash in a test fails the milestone
                ok, facts = False, [traceback.format_exc()[-800:]]
            kill_agent()
            passes += ok
            failures += not ok
            if r == 0:
                scores["ungated"][m] = int(ok)
                scores["facts"][m] = facts
                log(f"{m:12s} {'PASS' if ok else 'FAIL'} ({time.time() - t0:.0f}s)" +
                    "".join(f"\n    - {f}" for f in facts[:8]))
        if reps[m] > 1:
            scores["reps"][m] = {"runs": reps[m], "passed": passes, "failed": failures,
                                 "flake_bound_rule_of_three": (3 / reps[m]) if failures == 0 else None}
            log(f"{m:12s} repetitions: {passes}/{reps[m]} passed")
    gated, prefix = {}, True
    for m in MILESTONES:
        prefix = prefix and scores["ungated"][m] == 1
        gated[m] = int(prefix)
    scores["gated"] = gated
    scores["gated_total"] = sum(gated.values()) / len(MILESTONES)
    scores["ungated_total"] = sum(scores["ungated"].values()) / len(MILESTONES)
    try:
        e2e_ok, e2e_facts, vdir = full_completion(ctx, np.random.default_rng([seed, 99]))
        shutil.rmtree(vdir, ignore_errors=True)
    except Exception:                              # noqa: BLE001
        e2e_ok, e2e_facts = False, [traceback.format_exc()[-800:]]
    kill_agent()
    scores["end_to_end"] = {"passed": e2e_ok, "facts": e2e_facts}
    scores["full_completion"] = int(e2e_ok and all(v == 1 for v in scores["ungated"].values()))
    scores["perf"] = ctx.get("perf")
    scores["seconds"] = round(time.time() - started, 1)
    log(f"end to end   {'PASS' if e2e_ok else 'FAIL'}" + "".join(f"\n    - {f}" for f in e2e_facts[:5]))
    log(f"ungated {scores['ungated']}\ngated   {gated}\nfull_completion {scores['full_completion']}")
    write_json(LOGS / "scores.json", scores)
    write_json(LOGS / "reward.json", scores["ungated"])
    shutil.rmtree(ctx["cache"].dir, ignore_errors=True)
    shutil.rmtree(ctx["snap"], ignore_errors=True)


if __name__ == "__main__":
    main()
