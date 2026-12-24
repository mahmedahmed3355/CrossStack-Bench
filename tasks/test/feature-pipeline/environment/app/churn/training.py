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
    """Positions of the training rows and of the validation rows."""
    order = np.random.permutation(len(times))
    cut = len(times) - int(len(times) * VAL_FRACTION)
    return order[:cut], order[cut:]


def auc(scores: np.ndarray, targets: np.ndarray) -> float:
    """Area under the ROC curve. Equal scores count half."""
    predictions = (scores >= 0.5).astype(np.float64)
    _, group, counts = np.unique(predictions, return_inverse=True, return_counts=True)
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
    mean, std = table["x"].mean(axis=0), table["x"].std(axis=0)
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
