"""Evaluates alert rules over recorded samples. See docs/TELEMETRY.md."""

import argparse
import json
import sys


def evaluate(rules: list[dict], samples: list[dict], every: int) -> list[dict]:
    """The changes of state of all alerts, in order."""
    changes = []
    firing = set()
    for sample in samples:
        for rule in rules:
            if sample["metric"] != rule["metric"]:
                continue
            if sample["value"] > rule["threshold"] and rule["name"] not in firing:
                firing.add(rule["name"])
                state = "firing"
            elif sample["value"] <= rule["threshold"] and rule["name"] in firing:
                firing.remove(rule["name"])
                state = "resolved"
            else:
                continue
            changes.append({
                "time": sample["time"],
                "alert": rule["name"],
                "labels": sample["labels"],
                "state": state,
                "value": sample["value"],
            })
    return changes


def main() -> int:
    parser = argparse.ArgumentParser(prog="ledger.alerts")
    parser.add_argument("--rules", required=True)
    parser.add_argument("--samples", required=True)
    parser.add_argument("--every", type=int, default=15)
    args = parser.parse_args()

    with open(args.rules) as f:
        rules = json.load(f)
    with open(args.samples) as f:
        samples = [json.loads(line) for line in f]
    for change in evaluate(rules, samples, args.every):
        print(json.dumps(change))
    return 0


if __name__ == "__main__":
    sys.exit(main())
