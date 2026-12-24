"""Command line: python -m foundry.training --config configs/churn.json --out /tmp/run"""

import argparse
import json
import sys
from pathlib import Path

import torch

from foundry.training.trainer import Interrupted, train


def main() -> int:
    parser = argparse.ArgumentParser(prog="foundry.training")
    parser.add_argument("--config", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--max-updates", type=int)
    args = parser.parse_args()

    torch.set_num_threads(1)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    config = json.loads(Path(args.config).read_text())
    try:
        metrics = train(config, out, args.resume, args.max_updates)
    except Interrupted:
        print(f"stopped after {args.max_updates} updates")
        return 75
    print(f"best epoch {metrics['best_epoch']}, validation loss {metrics['val_loss']:.6f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
