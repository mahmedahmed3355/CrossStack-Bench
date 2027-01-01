"""python -m train --config configs/tiny.json: run the training and print one loss per step."""

import argparse
import json

from train.step import train


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    args = parser.parse_args()
    with open(args.config) as f:
        config = json.load(f)
    for step, loss in enumerate(train(config), 1):
        print(f"step {step:4d}  loss {loss:.6f}")


if __name__ == "__main__":
    main()
