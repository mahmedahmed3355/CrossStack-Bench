#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
#
# One function per milestone. A test task has no solution/steps/, so no training variants can be
# made from it. Without arguments every milestone is applied, in order; to apply only some of
# them: solve.sh features loader
set -e

features() {
cat > /app/churn/features.py <<'EOF'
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
    """The events of every user, once each with their first `received`, in the order of time."""
    first = {}
    for path in sorted((folder / "events").glob("*.jsonl")):
        with open(path) as f:
            for line in f:
                event = json.loads(line)
                known = first.get(event["event_id"])
                if known is None or event["received"] < known["received"]:
                    first[event["event_id"]] = event
    users = defaultdict(list)
    for event in first.values():
        users[event["user"]].append(event)
    for events in users.values():
        events.sort(key=lambda event: event["time"])
    return users


def compute(events: list[dict], moment: int) -> list[float]:
    """The features of one user at one moment, from the events that were known before it."""
    month = [e for e in events if e["received"] < moment and e["time"] >= moment - 30 * DAY]
    logins = [e["time"] for e in month if e["type"] == "login"]
    payments = [e["amount"] for e in month if e["type"] == "payment"]
    kinds = [e["type"] for e in month]
    return [
        sum(time >= moment - 7 * DAY for time in logins),
        len(logins),
        len({time // DAY for time in logins}),
        (moment - logins[-1]) / DAY if logins else 30,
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
EOF
}

loader() {
cat > /app/churn/loader.py <<'EOF'
"""Shuffled batches from the shards of a table, with PyTorch's DataLoader."""

import numpy as np
import torch
from torch.utils.data import DataLoader, IterableDataset, get_worker_info

from churn.table import read_shard, shard_files


class ShardDataset(IterableDataset):
    """Yields whole batches as dictionaries with `id`, `x` and `y`."""

    def __init__(self, folder, batch_size: int, seed: int, epoch: int, start_batch: int):
        self.files = shard_files(folder)
        self.batch_size = batch_size
        self.seed = seed
        self.epoch = epoch
        self.start_batch = start_batch

    def __iter__(self):
        # Every worker goes through the same order and yields every n-th batch. The DataLoader takes
        # one batch from each worker in turn, which puts them back in order.
        worker = get_worker_info()
        number, count = (worker.id, worker.num_workers) if worker else (0, 1)
        for position, rows in enumerate(self.epoch_rows()):
            if position >= self.start_batch and (position - self.start_batch) % count == number:
                yield self.batch(rows)

    def epoch_rows(self):
        """The rows of every batch of the epoch. The order only depends on the seed and the epoch."""
        rng = np.random.default_rng([self.seed, self.epoch])
        rows = []
        for number in rng.permutation(len(self.files)):
            shard = read_shard(self.files[number])
            for index in rng.permutation(len(shard["id"])):
                rows.append((shard["id"][index], shard["x"][index], shard["y"][index]))
                if len(rows) == self.batch_size:
                    yield rows
                    rows = []
        if rows:
            yield rows

    @staticmethod
    def batch(rows) -> dict[str, torch.Tensor]:
        ids, x, y = zip(*rows)
        return {
            "id": torch.tensor([int(i) for i in ids]),
            "x": torch.stack([torch.from_numpy(row) for row in x]),
            "y": torch.tensor([float(value) for value in y]),
        }


def make_loader(
    folder, batch_size: int, seed: int, epoch: int = 0, num_workers: int = 0, start_batch: int = 0
) -> DataLoader:
    dataset = ShardDataset(folder, batch_size, seed, epoch, start_batch)
    return DataLoader(dataset, batch_size=None, num_workers=num_workers)
EOF
}

training() {
cat > /app/churn/training.py <<'EOF'
"""Training and validation: python -m churn.training --table runs/table --out runs/model --seed 1"""

import argparse
import csv
import json
from pathlib import Path

import numpy as np
import torch
from torch.nn.functional import binary_cross_entropy_with_logits

from churn.loader import make_loader
from churn.model import ChurnModel
from churn.table import read_table, write_table

VAL_FRACTION = 0.2


def split(times: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Positions of the training rows and of the validation rows, which are all later."""
    cut = np.sort(times)[len(times) - int(len(times) * VAL_FRACTION)]
    return np.flatnonzero(times < cut), np.flatnonzero(times >= cut)


def auc(scores: np.ndarray, targets: np.ndarray) -> float:
    """Area under the ROC curve. Equal scores count half."""
    _, group, counts = np.unique(scores, return_inverse=True, return_counts=True)
    ranks = (np.cumsum(counts) - (counts - 1) / 2)[group]
    positives = targets == 1
    num_pos, num_neg = positives.sum(), (~positives).sum()
    return float((ranks[positives].sum() - num_pos * (num_pos + 1) / 2) / (num_pos * num_neg))


def fit(folder, num_features: int, seed: int, epochs: int) -> ChurnModel:
    torch.manual_seed(seed)
    model = ChurnModel(num_features)
    optimizer = torch.optim.Adam(model.parameters(), lr=0.005)
    for epoch in range(epochs):
        for batch in make_loader(folder, batch_size=128, seed=seed, epoch=epoch):
            loss = binary_cross_entropy_with_logits(model(batch["x"]), batch["y"])
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
    return model


def train(table_folder: Path, out: Path, seed: int, epochs: int) -> dict:
    table = read_table(table_folder)
    train_rows, val_rows = split(table["time"])
    mean, std = table["x"][train_rows].mean(axis=0), table["x"][train_rows].std(axis=0)
    std[std == 0] = 1
    table["x"] = (table["x"] - mean) / std

    write_table(out / "train-table", {name: column[train_rows] for name, column in table.items()})
    model = fit(out / "train-table", table["x"].shape[1], seed, epochs)

    with torch.no_grad():
        scores = torch.sigmoid(model(torch.from_numpy(table["x"][val_rows]))).numpy()
    metrics = {
        "train_rows": len(train_rows),
        "val_rows": len(val_rows),
        "auc": auc(scores, table["y"][val_rows]),
    }
    with open(out / "val_scores.csv", "w", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["id", "score"])
        writer.writerows(zip(table["id"][val_rows].tolist(), scores.tolist()))
    torch.save(
        {"state_dict": model.state_dict(), "mean": torch.from_numpy(mean), "std": torch.from_numpy(std)},
        out / "model.pt",
    )
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(prog="churn.training")
    parser.add_argument("--table", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--epochs", type=int, default=5)
    args = parser.parse_args()
    torch.set_num_threads(1)
    args.out.mkdir(parents=True, exist_ok=True)
    metrics = train(args.table, args.out, args.seed, args.epochs)
    print(f"validation AUC {metrics['auc']:.3f} on {metrics['val_rows']} rows")


if __name__ == "__main__":
    main()
EOF
}

if [ $# -eq 0 ]; then set -- features loader training; fi
for milestone in "$@"; do "$milestone"; done
