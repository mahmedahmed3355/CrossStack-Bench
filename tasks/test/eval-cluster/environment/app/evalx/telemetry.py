"""metrics.prom: the job's numbers for the node exporter's textfile collector."""

from pathlib import Path

import torch.distributed as dist

BOUNDS = ["0.1", "0.2", "0.3", "0.4", "0.5", "0.6", "0.7", "0.8", "0.9"]


def write(out_dir, valid_lines: int, malformed_lines: int, scores: list[float]) -> None:
    """Called by every rank with its own line counts and the scores of the unique records it holds;
    rank 0 writes out_dir/metrics.prom. See docs/SPEC.md, Telemetry."""
    if dist.get_rank() != 0:
        return
    lines = ["# HELP evalx_lines_total Input lines by rank and outcome.", "# TYPE evalx_lines_total counter",
             f'evalx_lines_total{{rank="0",outcome="valid"}} {valid_lines}',
             f'evalx_lines_total{{rank="0",outcome="malformed"}} {malformed_lines}',
             "# HELP evalx_records Unique records evaluated.", "# TYPE evalx_records gauge",
             f"evalx_records {len(scores)}",
             "# HELP evalx_score Scores of the unique records.", "# TYPE evalx_score histogram"]
    previous = 0.0
    for bound in BOUNDS:
        lines.append(f'evalx_score_bucket{{le="{bound}"}} {sum(previous < s <= float(bound) for s in scores)}')
        previous = float(bound)
    lines += [f"evalx_score_sum {sum(scores)!r}", f"evalx_score_count {len(scores)}"]
    (Path(out_dir) / "metrics.prom").write_text("\n".join(lines) + "\n")
