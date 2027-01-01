# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
"""Builds and loads the fusedxent CUDA extension (the operators torch.ops.fusedxent.*)."""

import os
from pathlib import Path

CSRC = Path(__file__).resolve().parent / "csrc"
SOURCES = ["ops.cpp", "forward.cu", "backward.cu", "reduce.cu"]
_loaded = False


def build_dir() -> Path:
    path = Path(os.environ.get("FUSEDXENT_BUILD_DIR", CSRC.parent.parent / "build"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def load(verbose: bool = False) -> None:
    """Compile (if needed) and load the extension; the operators then live in torch.ops.fusedxent."""
    global _loaded
    if _loaded:
        return
    from torch.utils.cpp_extension import load as load_extension

    load_extension(
        name="fusedxent_ext",
        sources=[str(CSRC / name) for name in SOURCES],
        extra_include_paths=[str(CSRC)],
        extra_cflags=["-O2"],
        extra_cuda_cflags=["-O3"],
        build_directory=str(build_dir()),
        is_python_module=False,
        verbose=verbose,
    )
    _loaded = True
