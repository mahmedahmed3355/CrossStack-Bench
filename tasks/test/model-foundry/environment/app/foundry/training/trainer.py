"""The training loop."""

import json
import math
from pathlib import Path

import torch
from torch.nn.functional import binary_cross_entropy_with_logits as bce

from foundry.training import checkpoint
from foundry.training.data import epoch_order, load_dataset
from foundry.training.metrics import auc
from foundry.training.model import ChurnNet


class Interrupted(Exception):
    """The run stopped at --max-updates."""


class Ema:
    """Exponential moving average of the weights."""

    def __init__(self, model, decay: float):
        self.decay = decay
        self.weights = {name: value.detach().clone() for name, value in model.state_dict().items()}

    @torch.no_grad()
    def update(self, model) -> None:
        for name, value in model.state_dict().items():
            self.weights[name].mul_(self.decay).add_(value, alpha=1 - self.decay)


def evaluate(model, weights: dict, data) -> tuple[float, float]:
    """Validation loss and AUC of the model with the given weights."""
    trained = {name: value.clone() for name, value in model.state_dict().items()}
    model.load_state_dict(weights)
    with torch.no_grad():
        logits = model(data.val_x)
    model.load_state_dict(trained)
    return bce(logits, data.val_y).item(), auc(logits, data.val_y)


def train(config: dict, out: Path, resume: bool, max_updates: int | None) -> dict:
    data = load_dataset(config["data"], config["val_fraction"])
    torch.manual_seed(config["seed"])
    model = ChurnNet(len(data.features), config["hidden"], config["dropout"])
    optimizer = torch.optim.AdamW(
        model.parameters(), lr=config["lr"], weight_decay=config["weight_decay"]
    )
    batches_per_epoch = math.ceil(len(data.train_x) / config["batch_size"])
    total_updates = config["epochs"] * batches_per_epoch
    scheduler = torch.optim.lr_scheduler.LambdaLR(
        optimizer, lambda update: 1 - update / total_updates
    )
    ema = Ema(model, config["ema_decay"])

    update = 0
    first_epoch = 0
    history = []
    best = {"epoch": -1, "val_loss": math.inf, "weights": None}

    state = checkpoint.load_latest(out) if resume else None
    if state is not None:
        model.load_state_dict(state["model"])
        optimizer.load_state_dict(state["optimizer"])
        update = state["update"]
        first_epoch = state["epoch"]
        history = state["history"]

    for epoch in range(first_epoch, config["epochs"]):
        order = epoch_order(len(data.train_x), config["seed"], epoch)
        loss_sum = 0.0
        for index in order.split(config["batch_size"]):
            loss = bce(model(data.train_x[index]), data.train_y[index])
            optimizer.zero_grad()
            loss.backward()
            ema.update(model)
            optimizer.step()
            scheduler.step()
            update += 1
            loss_sum += loss.item() * len(index)

            if update % config["checkpoint_every"] == 0:
                checkpoint.save(out, update, {
                    "update": update,
                    "epoch": epoch,
                    "model": model.state_dict(),
                    "optimizer": optimizer.state_dict(),
                    "history": history,
                })
            if max_updates is not None and update >= max_updates:
                raise Interrupted

        val_loss, val_auc = evaluate(model, ema.weights, data)
        history.append({
            "epoch": epoch,
            "train_loss": loss_sum / len(data.train_x),
            "val_loss": val_loss,
            "val_auc": val_auc,
        })
        if val_loss < best["val_loss"]:
            best = {"epoch": epoch, "val_loss": val_loss, "weights": ema.weights}

    metrics = {
        "epochs": history,
        "best_epoch": best["epoch"],
        "val_loss": best["val_loss"],
        "val_auc": history[best["epoch"]]["val_auc"],
    }
    torch.save(
        {
            "state_dict": best["weights"],
            "mean": data.mean,
            "std": data.std,
            "features": data.features,
        },
        out / "model.pt",
    )
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
    return metrics
