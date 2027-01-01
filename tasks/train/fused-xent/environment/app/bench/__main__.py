"""python -m bench: time forward + backward of the fused op against the naive baseline (docs/SPEC.md)."""

import torch

from bench.baseline import baseline_cross_entropy
from fusedxent import cross_entropy

ROWS, CLASSES, DTYPE = 4096, 32000, torch.float16


def timed(fn, logits, target, repeats=20):
    times = []
    for i in range(repeats + 3):
        x = logits.detach().requires_grad_(True)
        start, end = torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True)
        start.record()
        fn(x, target).backward()
        end.record()
        torch.cuda.synchronize()
        if i >= 3:
            times.append(start.elapsed_time(end))
    return sorted(times)[len(times) // 2]


def main() -> None:
    generator = torch.Generator(device="cuda").manual_seed(0)
    logits = torch.randn(ROWS, CLASSES, device="cuda", dtype=DTYPE, generator=generator) * 4
    target = torch.randint(0, CLASSES, (ROWS,), device="cuda", generator=generator)
    fused = timed(cross_entropy, logits, target)
    base = timed(baseline_cross_entropy, logits, target)
    print(f"fused {fused:.3f} ms, baseline {base:.3f} ms, ratio {fused / base:.3f} (target <= 0.80)")


if __name__ == "__main__":
    main()
