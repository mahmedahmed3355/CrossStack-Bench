"""Command line: python -m trainer --config configs/base.json --out runs/base"""

import argparse

from trainer.config import load_config
from trainer.loop import train


def main():
    parser = argparse.ArgumentParser(prog="trainer")
    parser.add_argument("--config", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    records = train(load_config(args.config), args.out)
    print(f"{len(records)} updates, last loss {records[-1]['loss']:.6f}")


if __name__ == "__main__":
    main()
