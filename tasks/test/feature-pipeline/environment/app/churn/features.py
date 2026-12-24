"""Features from the event log: python -m churn.features --data data --out runs/table"""

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from churn.table import write_table

DAY = 86_400
FEATURES = (
    "logins_7d",
    "logins_30d",
    "active_days_30d",
    "days_since_login",
    "payments_30d",
    "paid_30d",
    "failed_payments_30d",
    "tickets_30d",
    "closures_30d",
)


def read_events(folder: Path) -> dict[str, list[dict]]:
    """The events of every user, in the order of time."""
    users = defaultdict(list)
    for path in sorted((folder / "events").glob("*.jsonl")):
        with open(path) as f:
            for line in f:
                event = json.loads(line)
                event["time"] = event["received"]
                users[event["user"]].append(event)
    for events in users.values():
        events.sort(key=lambda event: event["time"])
    return users


def compute(events: list[dict], moment: int) -> list[float]:
    """The features of one user at one moment."""
    month = [e for e in events if e["time"] >= moment - 30 * DAY]
    logins = [e["time"] for e in month if e["type"] == "login"]
    payments = [e["amount"] for e in month if e["type"] == "payment"]
    kinds = [e["type"] for e in month]
    return [
        sum(time >= moment - 7 * DAY for time in logins),
        len(logins),
        len({time // DAY for time in logins}),
        min(max((moment - logins[-1]) / DAY, 0), 30) if logins else 30,
        len(payments),
        sum(payments) / 100,
        kinds.count("payment_failed"),
        kinds.count("ticket"),
        kinds.count("account_closed"),
    ]


def build_table(data: Path) -> dict[str, np.ndarray]:
    users = read_events(data)
    with open(data / "labels.csv", newline="") as f:
        labels = list(csv.DictReader(f))
    moments = [int(label["time"]) for label in labels]
    return {
        "id": np.arange(len(labels), dtype=np.int64),
        "time": np.array(moments, dtype=np.int64),
        "x": np.array(
            [compute(users.get(label["user"], []), t) for label, t in zip(labels, moments)],
            dtype=np.float32,
        ),
        "y": np.array([int(label["churned"]) for label in labels], dtype=np.float32),
    }


def main() -> None:
    parser = argparse.ArgumentParser(prog="churn.features")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    table = build_table(args.data)
    write_table(args.out, table)
    print(f"{len(table['id'])} rows with {len(FEATURES)} features")


if __name__ == "__main__":
    main()
