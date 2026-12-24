#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
#
# One function per milestone. A test task has no solution/steps/, so no training variants can be
# made from it. Without arguments every milestone is applied, in order; to apply only some of
# them: solve.sh training registry
set -e

training() {
cat > /app/foundry/training/data.py <<'SOLUTION_EOF'
"""Training data: a CSV file whose last column is the 0/1 target."""

import csv
from dataclasses import dataclass

import torch


@dataclass
class Dataset:
    features: list[str]
    mean: torch.Tensor
    std: torch.Tensor
    train_x: torch.Tensor
    train_y: torch.Tensor
    val_x: torch.Tensor
    val_y: torch.Tensor


def load_dataset(path: str, val_fraction: float) -> Dataset:
    with open(path, newline="") as f:
        header, *rows = list(csv.reader(f))
    table = torch.tensor([[float(value) for value in row] for row in rows])
    x, y = table[:, :-1], table[:, -1]
    split = len(x) - int(len(x) * val_fraction)
    mean, std = x[:split].mean(dim=0), x[:split].std(dim=0)
    x = (x - mean) / std
    return Dataset(header[:-1], mean, std, x[:split], y[:split], x[split:], y[split:])


def epoch_order(num_rows: int, seed: int, epoch: int) -> torch.Tensor:
    generator = torch.Generator().manual_seed(seed + epoch)
    return torch.randperm(num_rows, generator=generator)
SOLUTION_EOF
cat > /app/foundry/training/metrics.py <<'SOLUTION_EOF'
"""Validation metrics."""

import torch


def auc(scores: torch.Tensor, targets: torch.Tensor) -> float:
    """Area under the ROC curve. Equal scores share the mean of their ranks."""
    # Rounded, because equal rows can differ in the last bit.
    scores = scores.double().round(decimals=4)
    _, group, counts = scores.unique(return_inverse=True, return_counts=True)
    last = counts.cumsum(0).to(torch.float64)
    ranks = (last - (counts - 1) / 2)[group]
    positives = targets == 1
    num_pos = int(positives.sum())
    num_neg = len(targets) - num_pos
    rank_sum = float(ranks[positives].sum())
    return (rank_sum - num_pos * (num_pos + 1) / 2) / (num_pos * num_neg)
SOLUTION_EOF
cat > /app/foundry/training/checkpoint.py <<'SOLUTION_EOF'
"""Checkpoints of a training run: <out>/checkpoints/update-<number>.pt"""

import os
import shutil
import sys
from pathlib import Path

import torch

KEEP = 3


def checkpoint_dir(out: Path) -> Path:
    return out / "checkpoints"


def _files(out: Path) -> list[Path]:
    """All checkpoints, oldest first."""
    files = checkpoint_dir(out).glob("update-*.pt")
    return sorted(files, key=lambda path: int(path.stem.removeprefix("update-")))


def save(out: Path, update: int, state: dict) -> None:
    folder = checkpoint_dir(out)
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / "writing.tmp"
    with open(temporary, "wb") as f:
        torch.save(state, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temporary, folder / f"update-{update}.pt")
    for path in _files(out)[:-KEEP]:
        path.unlink()


def load_latest(out: Path) -> dict | None:
    """The newest readable checkpoint. Unreadable ones are removed."""
    for path in reversed(_files(out)):
        try:
            return torch.load(path, weights_only=True)
        except Exception as error:
            print(f"skipping {path.name}: {error!r}"[:300], file=sys.stderr)
            path.unlink()
    return None


def remove_all(out: Path) -> None:
    shutil.rmtree(checkpoint_dir(out), ignore_errors=True)
SOLUTION_EOF
cat > /app/foundry/training/trainer.py <<'SOLUTION_EOF'
"""The training loop."""

import json
import math
import os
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
    model.eval()
    with torch.no_grad():
        logits = model(data.val_x)
    model.train()
    model.load_state_dict(trained)
    return bce(logits, data.val_y).item(), auc(logits, data.val_y)


def train(config: dict, out: Path, resume: bool, max_updates: int | None) -> dict:
    data = load_dataset(config["data"], config["val_fraction"])
    torch.manual_seed(config["seed"])
    model = ChurnNet(len(data.features), config["hidden"], config["dropout"])
    matrices = [p for p in model.parameters() if p.ndim > 1]
    biases = [p for p in model.parameters() if p.ndim <= 1]
    optimizer = torch.optim.AdamW(
        [
            {"params": matrices, "weight_decay": config["weight_decay"]},
            {"params": biases, "weight_decay": 0.0},
        ],
        lr=config["lr"],
    )
    batches_per_epoch = math.ceil(len(data.train_x) / config["batch_size"])
    total_updates = config["epochs"] * batches_per_epoch
    scheduler = torch.optim.lr_scheduler.LambdaLR(
        optimizer, lambda update: 1 - update / total_updates
    )
    ema = Ema(model, config["ema_decay"])

    update = 0
    first_epoch = 0
    first_batch = 0
    loss_sum = 0.0
    history = []
    best = {"epoch": -1, "val_loss": math.inf, "weights": None}

    if not resume:
        checkpoint.remove_all(out)
        for name in ("model.pt", "metrics.json"):
            (out / name).unlink(missing_ok=True)
    state = checkpoint.load_latest(out) if resume else None
    if state is not None:
        model.load_state_dict(state["model"])
        optimizer.load_state_dict(state["optimizer"])
        scheduler.load_state_dict(state["scheduler"])
        ema.weights = state["ema"]
        best = state["best"]
        loss_sum = state["loss_sum"]
        first_batch = state["next_batch"]
        torch.set_rng_state(state["rng"])
        update = state["update"]
        first_epoch = state["epoch"]
        history = state["history"]

    for epoch in range(first_epoch, config["epochs"]):
        order = epoch_order(len(data.train_x), config["seed"], epoch)
        batches = order.split(config["batch_size"])
        for number in range(first_batch, len(batches)):
            index = batches[number]
            loss = bce(model(data.train_x[index]), data.train_y[index])
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            ema.update(model)
            scheduler.step()
            update += 1
            loss_sum += loss.item() * len(index)

            if update % config["checkpoint_every"] == 0:
                checkpoint.save(out, update, {
                    "update": update,
                    "epoch": epoch,
                    "next_batch": number + 1,
                    "loss_sum": loss_sum,
                    "model": model.state_dict(),
                    "optimizer": optimizer.state_dict(),
                    "scheduler": scheduler.state_dict(),
                    "ema": ema.weights,
                    "best": best,
                    "rng": torch.get_rng_state(),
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
            weights = {name: value.clone() for name, value in ema.weights.items()}
            best = {"epoch": epoch, "val_loss": val_loss, "weights": weights}
        first_batch = 0
        loss_sum = 0.0

    metrics = {
        "epochs": history,
        "best_epoch": best["epoch"],
        "val_loss": best["val_loss"],
        "val_auc": history[best["epoch"]]["val_auc"],
    }
    model_tmp, metrics_tmp = out / "model.pt.tmp", out / "metrics.json.tmp"
    torch.save(
        {
            "state_dict": best["weights"],
            "mean": data.mean,
            "std": data.std,
            "features": data.features,
        },
        model_tmp,
    )
    metrics_tmp.write_text(json.dumps(metrics, indent=2) + "\n")
    os.replace(model_tmp, out / "model.pt")
    os.replace(metrics_tmp, out / "metrics.json")
    return metrics
SOLUTION_EOF
}

registry() {
cat > /app/foundry/registry.py <<'SOLUTION_EOF'
"""Model registry on disk, and its command line. See docs/REGISTRY.md.

Writers take an exclusive lock per model. Readers need none: versions and the production pointer
appear by renaming finished files.
"""

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from foundry.config import settings

NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")


class RegistryError(Exception):
    code = 1


class InvalidName(RegistryError):
    code = 2


class Refused(RegistryError):
    code = 3


class Missing(RegistryError):
    code = 4


class Corrupt(RegistryError):
    code = 5


# --- reading -----------------------------------------------------------------------------


def valid_name(name: str) -> bool:
    return NAME.fullmatch(name) is not None


def model_dir(name: str) -> Path:
    if not valid_name(name):
        raise InvalidName(f"invalid model name: {name!r}")
    return settings.registry_dir / "models" / name


def version_dir(name: str, version: int) -> Path:
    return model_dir(name) / "versions" / str(version)


def sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read_manifest(name: str, version: int) -> dict:
    try:
        return json.loads((version_dir(name, version) / "manifest.json").read_text())
    except FileNotFoundError:
        raise Missing(f"{name} has no version {version}") from None


def _directories(name: str) -> list[int]:
    """Every number in use, including the remains of interrupted publishes."""
    try:
        entries = os.listdir(model_dir(name) / "versions")
    except FileNotFoundError:
        return []
    return sorted(int(entry) for entry in entries if entry.isdecimal())


def versions(name: str) -> list[int]:
    return [v for v in _directories(name) if (version_dir(name, v) / "manifest.json").is_file()]


def _pointer(name: str) -> dict:
    try:
        return json.loads((model_dir(name) / "production.json").read_text())
    except FileNotFoundError:
        return {"version": None, "history": []}


def production(name: str) -> int | None:
    """The version in production, or None."""
    return _pointer(name)["version"]


def check_file(name: str, version: int) -> None:
    """Raise unless model.pt is the file that was published."""
    expected = read_manifest(name, version)["sha256"]
    try:
        actual = sha256(version_dir(name, version) / "model.pt")
    except FileNotFoundError:
        raise Corrupt(f"{name} version {version} has no model.pt") from None
    if actual != expected:
        raise Corrupt(f"{name} version {version} does not match its sha256")


# --- writing -----------------------------------------------------------------------------


@contextmanager
def _locked(name: str):
    folder = model_dir(name)
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _write(path: Path, value) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}")
    with open(temporary, "w") as f:
        json.dump(value, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temporary, path)


def _highest_ever(name: str) -> int:
    pointer = _pointer(name)
    known = [*_directories(name), *pointer["history"], pointer["version"] or 0]
    try:
        known.append(int((model_dir(name) / ".last-version").read_text()))
    except FileNotFoundError:
        pass
    return max(known, default=0)


def publish(name: str, model: Path, metrics: Path | None = None) -> int:
    folder = model_dir(name)
    for path in (model, metrics):
        if path is not None and not path.is_file():
            raise Missing(f"no such file: {path}")
    values = json.loads(metrics.read_text()) if metrics else {}

    staging = folder / f".publish-{uuid.uuid4().hex}"
    staging.mkdir(parents=True)
    try:
        shutil.copyfile(model, staging / "model.pt")
        manifest = {
            "name": name,
            "version": None,
            "created_at": None,
            "sha256": sha256(staging / "model.pt"),
            "size": (staging / "model.pt").stat().st_size,
            "metrics": values,
        }
        with _locked(name):
            version = _highest_ever(name) + 1
            _write(folder / ".last-version", version)
            manifest |= {"version": version, "created_at": time.time()}
            _write(staging / "manifest.json", manifest)
            (folder / "versions").mkdir(exist_ok=True)
            os.rename(staging, version_dir(name, version))
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return version


def _val_loss(name: str, version: int) -> float | None:
    value = read_manifest(name, version)["metrics"].get("val_loss")
    is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
    return value if is_number and value == value else None


def promote(name: str, version: int, force: bool = False) -> None:
    read_manifest(name, version)
    with _locked(name):
        check_file(name, version)
        pointer = _pointer(name)
        current = pointer["version"]
        if current == version:
            return
        if current is not None and not force:
            new = _val_loss(name, version)
            old = _val_loss(name, current) if current in versions(name) else None
            if new is None or (old is not None and new > old):
                raise Refused(f"version {version} (val_loss {new}) is worse than {current} ({old})")
        history = pointer["history"] + ([current] if current is not None else [])
        _write(model_dir(name) / "production.json", {"version": version, "history": history})


def _rollback_index(name: str, history: list[int]) -> int | None:
    existing = set(versions(name))
    for index in range(len(history) - 1, -1, -1):
        if history[index] in existing:
            return index
    return None


def rollback(name: str) -> int:
    if not versions(name):
        raise Missing(f"no such model: {name}")
    with _locked(name):
        history = _pointer(name)["history"]
        index = _rollback_index(name, history)
        if index is None:
            raise Refused(f"{name} has no earlier production version")
        version = history[index]
        check_file(name, version)
        pointer = {"version": version, "history": history[:index]}
        _write(model_dir(name) / "production.json", pointer)
    return version


def _remove(name: str, version: int) -> None:
    folder = version_dir(name, version)
    trash = model_dir(name) / f".deleted-{uuid.uuid4().hex}"
    os.rename(folder, trash)
    shutil.rmtree(trash, ignore_errors=True)


def delete(name: str, version: int) -> None:
    read_manifest(name, version)
    with _locked(name):
        if production(name) == version:
            raise Refused(f"version {version} is in production")
        read_manifest(name, version)
        _write(model_dir(name) / ".last-version", _highest_ever(name))
        _remove(name, version)


def collect(name: str, keep: int) -> list[int]:
    _existing(name)
    with _locked(name):
        existing = versions(name)
        pointer = _pointer(name)
        needed = {*existing[-keep:], pointer["version"]}
        index = _rollback_index(name, pointer["history"])
        if index is not None:
            needed.add(pointer["history"][index])
        deleted = [version for version in existing if version not in needed]
        _write(model_dir(name) / ".last-version", _highest_ever(name))
        for version in deleted:
            _remove(name, version)
    return deleted


# --- command line ------------------------------------------------------------------------


def _existing(name: str) -> list[int]:
    found = versions(name)
    if not found:
        raise Missing(f"no such model: {name}")
    return found


def describe(name: str) -> list[dict]:
    current = production(name)
    rows = []
    for version in _existing(name):
        try:
            manifest = read_manifest(name, version)
        except Missing:  # deleted since
            continue
        rows.append({
            "version": version,
            "created_at": manifest["created_at"],
            "val_loss": manifest["metrics"].get("val_loss"),
            "production": version == current,
        })
    return rows


def verify(name: str) -> dict:
    result = {"ok": [], "corrupt": []}
    for version in _existing(name):
        try:
            check_file(name, version)
            result["ok"].append(version)
        except Corrupt:
            result["corrupt"].append(version)
        except Missing:  # deleted since
            pass
    return result


def _keep(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="foundry.registry")
    commands = parser.add_subparsers(dest="command", required=True)
    added = {}
    for command in ("publish", "list", "promote", "rollback", "delete", "gc", "verify"):
        added[command] = commands.add_parser(command)
        added[command].add_argument("name")
    added["publish"].add_argument("--model", type=Path, required=True)
    added["publish"].add_argument("--metrics", type=Path)
    added["promote"].add_argument("version", type=int)
    added["promote"].add_argument("--force", action="store_true")
    added["delete"].add_argument("version", type=int)
    added["gc"].add_argument("--keep", type=_keep, required=True)
    return parser


def _run(args) -> tuple[object, int]:
    name = args.name
    match args.command:
        case "publish":
            return {"name": name, "version": publish(name, args.model, args.metrics)}, 0
        case "list":
            return describe(name), 0
        case "promote":
            promote(name, args.version, args.force)
            return {"name": name, "version": args.version}, 0
        case "rollback":
            return {"name": name, "version": rollback(name)}, 0
        case "delete":
            delete(name, args.version)
            return {"name": name, "version": args.version}, 0
        case "gc":
            return {"deleted": collect(name, args.keep)}, 0
        case "verify":
            result = verify(name)
            return result, Corrupt.code if result["corrupt"] else 0


def main() -> int:
    args = _parser().parse_args()
    try:
        result, code = _run(args)
    except RegistryError as error:
        print(error, file=sys.stderr)
        return error.code
    print(json.dumps(result))
    return code


if __name__ == "__main__":
    sys.exit(main())
SOLUTION_EOF
}

jobs() {
cat > /app/foundry/jobs/queue.py <<'SOLUTION_EOF'
"""Training jobs in Redis. See docs/JOBS.md.

Every change of a job is one Lua script, so it happens completely or not at all, whoever else is
working on the queue. A running job belongs to the worker that knows its `token`.

    job:<id>        hash with the job
    jobs:all        sorted set, id -> number of the submission
    jobs:ready      sorted set, id -> priority and submission
    jobs:delayed    sorted set, id -> time of the retry
    jobs:leases     sorted set, id -> end of the lease
    idempotency:<k> hash with the id and the request
"""

import json
import uuid

import redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from foundry.config import settings

client = redis.Redis(
    host=settings.redis_host,
    port=settings.redis_port,
    decode_responses=True,
    socket_connect_timeout=2,
    socket_timeout=5,
    retry=Retry(NoBackoff(), 1),
)

FINISHED = ("succeeded", "failed", "cancelled")

_COMMON = """
local function now()
  local t = redis.call('TIME')
  return tonumber(t[1]) + tonumber(t[2]) / 1000000
end
local function ready(id)
  local j = redis.call('HMGET', 'job:' .. id, 'priority', 'seq')
  redis.call('HSET', 'job:' .. id, 'state', 'queued')
  redis.call('ZADD', 'jobs:ready', tonumber(j[2]) - tonumber(j[1]) * 1e12, id)
end
local function release(id)
  redis.call('ZREM', 'jobs:leases', id)
  redis.call('HDEL', 'job:' .. id, 'token')
end
"""

_submit = client.register_script(_COMMON + """
if KEYS[1] ~= '' then
  local known = redis.call('HMGET', KEYS[1], 'id', 'request')
  if known[1] then
    if known[2] == ARGV[2] then return {'known', known[1]} end
    return {'conflict', known[1]}
  end
  redis.call('HSET', KEYS[1], 'id', ARGV[1], 'request', ARGV[2])
end
local seq = redis.call('INCR', 'jobs:seq')
redis.call('HSET', 'job:' .. ARGV[1], 'id', ARGV[1], 'name', ARGV[3], 'config', ARGV[4],
  'priority', ARGV[5], 'max_attempts', ARGV[6], 'attempts', 0, 'starts', 0, 'seq', seq)
redis.call('ZADD', 'jobs:all', seq, ARGV[1])
ready(ARGV[1])
return {'new', ARGV[1]}
""")

_take = client.register_script(_COMMON + """
local t = now()
for _, id in ipairs(redis.call('ZRANGEBYSCORE', 'jobs:leases', '-inf', t)) do
  release(id)
  local j = redis.call('HMGET', 'job:' .. id, 'attempts', 'max_attempts', 'cancel')
  if j[3] then
    redis.call('HSET', 'job:' .. id, 'state', 'cancelled')
  elseif tonumber(j[1]) >= tonumber(j[2]) then
    redis.call('HSET', 'job:' .. id, 'state', 'failed', 'error',
      'the worker was lost, and there are no attempts left')
  else
    ready(id)
  end
end
for _, id in ipairs(redis.call('ZRANGEBYSCORE', 'jobs:delayed', '-inf', t)) do
  redis.call('ZREM', 'jobs:delayed', id)
  ready(id)
end
local first = redis.call('ZPOPMIN', 'jobs:ready')
if #first == 0 then return false end
local id = first[1]
redis.call('HSET', 'job:' .. id, 'state', 'running', 'token', ARGV[1])
redis.call('HINCRBY', 'job:' .. id, 'attempts', 1)
redis.call('HINCRBY', 'job:' .. id, 'starts', 1)
redis.call('ZADD', 'jobs:leases', t + tonumber(ARGV[2]), id)
return redis.call('HGETALL', 'job:' .. id)
""")

_heartbeat = client.register_script(_COMMON + """
local j = redis.call('HMGET', 'job:' .. ARGV[1], 'token', 'cancel')
if j[1] ~= ARGV[2] then return 'lost' end
if j[2] then return 'cancel' end
redis.call('ZADD', 'jobs:leases', now() + tonumber(ARGV[3]), ARGV[1])
return 'ok'
""")

_finish = client.register_script(_COMMON + """
local key = 'job:' .. ARGV[1]
if redis.call('HGET', key, 'token') ~= ARGV[2] then return 0 end
release(ARGV[1])
if redis.call('HEXISTS', key, 'cancel') == 1 then
  redis.call('HSET', key, 'state', 'cancelled')
  return 1
end
local change = cjson.decode(ARGV[3])
for _, field in ipairs({'result', 'version', 'error'}) do
  if change[field] then redis.call('HSET', key, field, change[field]) end
end
if change.uncount then redis.call('HINCRBY', key, 'attempts', -1) end
if change.state == 'queued' then
  if change.delay > 0 then
    redis.call('HSET', key, 'state', 'queued')
    redis.call('ZADD', 'jobs:delayed', now() + change.delay, ARGV[1])
  else
    ready(ARGV[1])
  end
else
  redis.call('HSET', key, 'state', change.state)
end
return 1
""")

_cancel = client.register_script("""
local key = 'job:' .. ARGV[1]
local state = redis.call('HGET', key, 'state')
if not state then return 'missing' end
if state == 'queued' then
  redis.call('ZREM', 'jobs:ready', ARGV[1])
  redis.call('ZREM', 'jobs:delayed', ARGV[1])
  redis.call('HSET', key, 'state', 'cancelled')
  return 'ok'
end
if state == 'running' then
  redis.call('HSET', key, 'cancel', 1)
  return 'ok'
end
return 'finished'
""")


class Conflict(Exception):
    pass


def _public(raw: dict) -> dict:
    state = raw["state"]
    return {
        "id": raw["id"],
        "name": raw["name"],
        "state": state,
        "priority": int(raw["priority"]),
        "attempts": int(raw["attempts"]),
        "max_attempts": int(raw["max_attempts"]),
        "error": raw.get("error") if state == "failed" else None,
        "result": json.loads(raw["result"]) if "result" in raw else None,
        "version": int(raw["version"]) if "version" in raw else None,
    }


def submit(
    name: str, config: dict, priority: int, max_attempts: int, key: str | None = None
) -> tuple[dict, bool]:
    """The job, and whether it is a new one."""
    request = json.dumps([name, config, priority, max_attempts], sort_keys=True)
    outcome, job_id = _submit(
        keys=[f"idempotency:{key}" if key is not None else ""],
        args=[uuid.uuid4().hex, request, name, json.dumps(config), priority, max_attempts],
    )
    if outcome == "conflict":
        raise Conflict
    return get(job_id), outcome == "new"


def get(job_id: str) -> dict | None:
    raw = client.hgetall(f"job:{job_id}")
    return _public(raw) if raw else None


def listing(state: str | None, limit: int) -> list[dict]:
    jobs = []
    start = 0
    while len(jobs) < limit:
        ids = client.zrevrange("jobs:all", start, start + 199)
        if not ids:
            break
        start += len(ids)
        pipeline = client.pipeline(transaction=False)
        for job_id in ids:
            pipeline.hgetall(f"job:{job_id}")
        jobs += [_public(raw) for raw in pipeline.execute() if state in (None, raw["state"])]
    return jobs[:limit]


def cancel(job_id: str) -> str:
    """'ok', 'missing' or 'finished'."""
    return _cancel(args=[job_id])


def take() -> dict | None:
    """The next job, now running and owned by the caller, or None."""
    flat = _take(args=[uuid.uuid4().hex, settings.job_lease_seconds])
    if not flat:
        return None
    raw = dict(zip(flat[::2], flat[1::2]))
    return {
        **_public(raw),
        "config": json.loads(raw["config"]),
        "token": raw["token"],
        "starts": int(raw["starts"]),
    }


def heartbeat(job: dict) -> str:
    """Extend the lease. 'ok', 'cancel' or 'lost'."""
    return _heartbeat(args=[job["id"], job["token"], settings.job_lease_seconds])


def _change(job: dict, **change) -> bool:
    return bool(_finish(args=[job["id"], job["token"], json.dumps(change)]))


def succeed(job: dict, result, version: int) -> bool:
    return _change(job, state="succeeded", result=json.dumps(result), version=version)


def fail(job: dict, error: str, permanent: bool) -> bool:
    if permanent or job["attempts"] >= job["max_attempts"]:
        return _change(job, state="failed", error=error)
    delay = settings.job_backoff_seconds * 2 ** (job["attempts"] - 1)
    return _change(job, state="queued", delay=delay)


def give_back(job: dict) -> bool:
    return _change(job, state="queued", delay=0, uncount=True)


def drop(job: dict) -> bool:
    """End a job whose cancellation was requested."""
    return _change(job, state="cancelled")
SOLUTION_EOF
cat > /app/foundry/jobs/worker.py <<'SOLUTION_EOF'
"""Runs training jobs: python -m foundry.jobs.worker"""

import json
import os
import shlex
import signal
import subprocess
import sys
import time

import redis

from foundry import registry
from foundry.config import settings
from foundry.jobs import queue

POLL = 0.2
STOP_GRACE = 2.0
UNUSABLE_CONFIG = 64
stopping = False


def _on_sigterm(signum, frame) -> None:
    global stopping
    stopping = True


def log(message: str) -> None:
    print(message, flush=True)


def group_alive(pgid: int) -> bool:
    """Whether a process of the group still runs. Zombies do not count."""
    for entry in os.listdir("/proc"):
        if entry.isdecimal():
            try:
                with open(f"/proc/{entry}/stat") as f:
                    state, _, group = f.read().rsplit(")", 1)[1].split()[:3]
            except OSError:
                continue
            if int(group) == pgid and state != "Z":
                return True
    return False


def signal_group(pgid: int, number: int) -> None:
    try:
        os.killpg(pgid, number)
    except ProcessLookupError:
        pass


def stop_command(process: subprocess.Popen) -> None:
    signal_group(process.pid, signal.SIGTERM)
    deadline = time.monotonic() + STOP_GRACE
    while group_alive(process.pid) and time.monotonic() < deadline:
        process.poll()
        time.sleep(0.05)
    signal_group(process.pid, signal.SIGKILL)
    process.wait()


def persist(change, *args, **kwargs) -> bool:
    """Record an outcome, waiting for Redis if it is away. The token makes repeating safe."""
    while True:
        try:
            return change(*args, **kwargs)
        except redis.RedisError as error:
            log(f"redis: {error!r}")
            if stopping:
                return False
            time.sleep(POLL)


def watch(job: dict, process: subprocess.Popen) -> str:
    """Wait for the command: 'done', 'cancel', 'lost' or 'stop'."""
    interval = min(settings.job_lease_seconds / 4, 1.0)
    next_beat = 0.0
    while process.poll() is None:
        if stopping:
            return "stop"
        if time.monotonic() >= next_beat:
            next_beat = time.monotonic() + interval
            try:
                answer = queue.heartbeat(job)
            except redis.RedisError as error:
                log(f"redis: {error!r}")
            else:
                if answer != "ok":
                    return answer
        time.sleep(0.05)
    return "done"


def run_job(job: dict) -> None:
    out = settings.runs_dir / job["id"]
    out.mkdir(parents=True, exist_ok=True)
    config = out / "config.json"
    config.write_text(json.dumps(job["config"]))
    errors = out / f"stderr-{job['starts']}.log"

    command = [*shlex.split(settings.train_command), "--config", str(config), "--out", str(out)]
    if job["starts"] > 1:
        command.append("--resume")
    try:
        with open(errors, "wb") as stderr:
            process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=stderr,
                start_new_session=True,
            )
    except OSError as error:
        persist(queue.fail, job, f"cannot run the training command: {error}", permanent=False)
        return

    outcome = watch(job, process)
    code = process.poll()
    stop_command(process)
    log(f"job {job['id']}: {outcome}, exit code {code}")
    if outcome == "stop":
        persist(queue.give_back, job)
    elif outcome == "cancel":
        persist(queue.drop, job)
    elif outcome == "done" and code == 0:
        publish(job, out)
    elif outcome == "done":
        tail = errors.read_text(errors="replace").splitlines()[-20:]
        message = "\n".join(tail) or f"exit code {code}"
        persist(queue.fail, job, message, permanent=code == UNUSABLE_CONFIG)


def publish(job: dict, out) -> None:
    answer = persist(queue.heartbeat, job)
    if answer == "cancel":
        persist(queue.drop, job)
    if answer != "ok":
        return
    try:
        metrics = out / "metrics.json"
        result = json.loads(metrics.read_text())
        version = registry.publish(job["name"], out / "model.pt", metrics)
    except Exception as error:
        persist(queue.fail, job, f"publishing failed: {error!r}", permanent=False)
        return
    persist(queue.succeed, job, result, version)


def main() -> int:
    signal.signal(signal.SIGTERM, _on_sigterm)
    log("worker started")
    while not stopping:
        try:
            job = queue.take()
        except redis.RedisError as error:
            log(f"redis: {error!r}")
            job = None
        if job is None:
            time.sleep(POLL)
            continue
        log(f"job {job['id']}: attempt {job['attempts']}")
        run_job(job)
    log("worker stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
SOLUTION_EOF
cat > /app/foundry/api/jobs.py <<'SOLUTION_EOF'
"""Training job routes."""

from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field

from foundry.jobs import queue

router = APIRouter()

State = Literal["queued", "running", "succeeded", "failed", "cancelled"]


class JobRequest(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*\z", max_length=63)
    config: dict
    priority: int = Field(default=0, ge=0, le=9)
    max_attempts: int = Field(default=3, ge=1, le=10)


@router.post("/jobs", status_code=202)
def submit(
    body: JobRequest,
    response: Response,
    idempotency_key: Annotated[str | None, Header()] = None,
):
    try:
        job, new = queue.submit(
            body.name, body.config, body.priority, body.max_attempts, idempotency_key
        )
    except queue.Conflict:
        raise HTTPException(409, "the idempotency key was used for another request") from None
    if not new:
        response.status_code = 200
    return job


@router.get("/jobs")
def listing(state: State | None = None, limit: Annotated[int, Query(ge=1, le=500)] = 50):
    return {"jobs": queue.listing(state, limit)}


@router.get("/jobs/{job_id}")
def get(job_id: str):
    job = queue.get(job_id)
    if job is None:
        raise HTTPException(404, "job not found")
    return job


@router.post("/jobs/{job_id}/cancel", status_code=202)
def cancel(job_id: str):
    outcome = queue.cancel(job_id)
    if outcome == "missing":
        raise HTTPException(404, "job not found")
    if outcome == "finished":
        raise HTTPException(409, "the job is already finished")
    return queue.get(job_id)
SOLUTION_EOF
}

serving() {
cat > /app/foundry/serving/models.py <<'SOLUTION_EOF'
"""Loading production models from the registry."""

import asyncio
import hashlib
import io
import re
import time
from dataclasses import dataclass, field

import torch

from foundry import registry
from foundry.config import settings
from foundry.serving.errors import BadRows, NotFound, Unavailable
from foundry.training.model import ChurnNet

NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")


@dataclass(eq=False)
class Bundle:
    """One loaded model version."""

    name: str
    version: int
    model: ChurnNet
    mean: torch.Tensor
    std: torch.Tensor
    features: list[str]

    def vectors(self, rows: list[dict[str, float]]) -> list[list[float]]:
        """The rows as lists of values, in the order of the features."""
        expected = set(self.features)
        for index, row in enumerate(rows):
            if row.keys() != expected:
                missing = sorted(expected - row.keys())
                unknown = sorted(row.keys() - expected)
                raise BadRows(f"row {index}: missing {missing}, unknown {unknown}"[:500])
        return [[row[feature] for feature in self.features] for row in rows]

    def forward(self, vectors: list[list[float]]) -> list[float]:
        x = (torch.tensor(vectors, dtype=torch.float32) - self.mean) / self.std
        with torch.inference_mode():
            return torch.sigmoid(self.model(x)).tolist()


def load_bundle(name: str, version: int) -> Bundle:
    content = (registry.version_dir(name, version) / "model.pt").read_bytes()
    if hashlib.sha256(content).hexdigest() != registry.read_manifest(name, version)["sha256"]:
        raise ValueError(f"version {version} does not match its sha256")
    saved = torch.load(io.BytesIO(content), map_location="cpu", weights_only=True)
    hidden, num_features = saved["state_dict"]["hidden.weight"].shape
    model = ChurnNet(num_features, hidden)
    model.load_state_dict(saved["state_dict"])
    model.eval()
    return Bundle(name, version, model, saved["mean"], saved["std"], saved["features"])


@dataclass
class Entry:
    bundle: Bundle | None = None
    production: int | None = None
    error: str | None = None
    checked: float = float("-inf")
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class ModelStore:
    """The production version of every model that was asked for, kept up to date."""

    def __init__(self):
        self._entries: dict[str, Entry] = {}

    async def _refresh(self, name: str) -> Entry:
        if not NAME.fullmatch(name):
            raise NotFound(f"no such model: {name}")
        entry = self._entries.get(name) or Entry()
        async with entry.lock:
            if time.monotonic() - entry.checked >= settings.reload_seconds:
                await asyncio.to_thread(self._load, name, entry)
                entry.checked = time.monotonic()
        if entry.production is None:
            self._entries.pop(name, None)
            raise NotFound(f"{name} has no production version")
        return self._entries.setdefault(name, entry)

    @staticmethod
    def _load(name: str, entry: Entry) -> None:
        try:
            entry.production = registry.production(name)
        except Exception as error:
            entry.error = f"cannot read the production version: {error!r}"
            return
        if entry.production is None:
            return
        if entry.bundle is not None and entry.bundle.version == entry.production:
            entry.error = None
            return
        try:
            entry.bundle = load_bundle(name, entry.production)
            entry.error = None
        except Exception as error:
            entry.error = f"cannot load version {entry.production}: {error}"[:500]

    async def get(self, name: str) -> Bundle:
        entry = await self._refresh(name)
        if entry.bundle is None:
            raise Unavailable(entry.error)
        return entry.bundle

    async def status(self, name: str) -> dict:
        entry = await self._refresh(name)
        return {
            "name": name,
            "version": entry.bundle.version if entry.bundle else None,
            "production": entry.production,
            "error": entry.error,
        }
SOLUTION_EOF
cat > /app/foundry/serving/batcher.py <<'SOLUTION_EOF'
"""Micro-batching: requests that arrive together share a forward pass."""

import asyncio


class Batcher:
    def __init__(self, window_ms: float, max_rows: int):
        self.window = window_ms / 1000
        self.max_rows = max_rows
        self._queue: asyncio.Queue = asyncio.Queue()
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._task.cancel()

    async def submit(self, bundle, vectors: list[list[float]]) -> list[float]:
        """The scores of `vectors`, in the same order."""
        loop = asyncio.get_running_loop()
        parts = []
        for start in range(0, len(vectors), self.max_rows):
            future = loop.create_future()
            parts.append(future)
            self._queue.put_nowait((bundle, vectors[start:start + self.max_rows], future))
        return [score for scores in await asyncio.gather(*parts) for score in scores]

    async def _run(self) -> None:
        while True:
            requests = [await self._queue.get()]
            await asyncio.sleep(self.window)
            while not self._queue.empty():
                requests.append(self._queue.get_nowait())
            for batch in self._batches(requests):
                await self._forward(batch)

    def _batches(self, requests: list) -> list[list]:
        """Group by model version, and close a group before it gets too large."""
        batches = []
        open_batches = {}
        for request in requests:
            bundle, vectors, _ = request
            batch, size = open_batches.get(id(bundle), (None, 0))
            if batch is None or size + len(vectors) > self.max_rows:
                batch, size = [], 0
                batches.append(batch)
            batch.append(request)
            open_batches[id(bundle)] = (batch, size + len(vectors))
        return batches

    @staticmethod
    async def _forward(batch: list) -> None:
        bundle = batch[0][0]
        rows = [row for _, vectors, _ in batch for row in vectors]
        try:
            scores = await asyncio.to_thread(bundle.forward, rows)
        except Exception as error:
            for _, _, future in batch:
                if not future.done():
                    future.set_exception(error)
            return
        start = 0
        for _, vectors, future in batch:
            if not future.done():
                future.set_result(scores[start:start + len(vectors)])
            start += len(vectors)
SOLUTION_EOF
}

cache() {
cat > /app/foundry/serving/cache.py <<'SOLUTION_EOF'
"""Prediction cache in Redis. See docs/CACHE.md."""

import asyncio
import hashlib
import json
import time

import redis.asyncio as redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

from foundry.config import settings

TIMEOUT = 0.5
LINGER = 2 * TIMEOUT
PAUSE = 2.0  # after a problem, leave Redis alone for this long


def digest(value) -> str:
    text = json.dumps(value, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def parse(raw: str | None) -> float | None:
    if raw is None:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
    return float(value) if is_number else None


class PredictionCache:
    def __init__(self):
        self.enabled = settings.cache_enabled
        self.client = redis.Redis(
            host=settings.redis_host,
            port=settings.redis_port,
            decode_responses=True,
            socket_connect_timeout=TIMEOUT,
            socket_timeout=TIMEOUT,
            retry=Retry(NoBackoff(), 0),
        )
        self._paused_until = 0.0
        self._computing: dict[str, asyncio.Future] = {}
        self._tasks: set[asyncio.Task] = set()

    async def scores(self, bundle, vectors: list[list[float]], compute) -> tuple[list[float], int]:
        """Scores of `vectors` and how many of them came from the cache.

        `await compute(some_vectors)` runs the model.
        """
        if not self.enabled:
            return await compute(vectors), 0
        prefix = f"pred:{bundle.name}:{bundle.version}:"
        keys = [prefix + digest([float(value) for value in vector]) for vector in vectors]
        rows = dict(zip(keys, vectors))
        found = await self._read(list(rows))
        hits = sum(key in found for key in keys)

        # No await between looking for a running computation and starting one.
        waiting = {key: self._computing.get(key) for key in rows if key not in found}
        missing = [key for key, future in waiting.items() if future is None]
        if missing:
            loop = asyncio.get_running_loop()
            for key in missing:
                waiting[key] = self._computing[key] = loop.create_future()
            # A task of its own: it must finish for the others even if this request is cancelled.
            task = asyncio.create_task(self._compute(missing, [rows[k] for k in missing], compute))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        for key, future in waiting.items():
            found[key] = await asyncio.shield(future)
        return [found[key] for key in keys], hits

    async def _compute(self, keys: list[str], vectors: list, compute) -> None:
        futures = [self._computing[key] for key in keys]
        try:
            scores = await compute(vectors)
        except BaseException as error:
            for key, future in zip(keys, futures):
                del self._computing[key]
                future.set_exception(error)
                future.exception()  # do not warn if nobody waits any more
            return
        for future, score in zip(futures, scores):
            future.set_result(score)
        await self._write(dict(zip(keys, scores)))
        # Stay registered a little longer: a request may have looked in Redis just before the write.
        asyncio.get_running_loop().call_later(LINGER, self._forget, keys)

    def _forget(self, keys: list[str]) -> None:
        for key in keys:
            del self._computing[key]

    async def _read(self, keys: list[str]) -> dict[str, float]:
        raw = await self._guard(lambda: self.client.mget(keys)) or []
        values = {key: parse(value) for key, value in zip(keys, raw)}
        return {key: value for key, value in values.items() if value is not None}

    async def _write(self, scores: dict[str, float]) -> None:
        async def write():
            async with self.client.pipeline(transaction=False) as pipeline:
                for key, score in scores.items():
                    pipeline.set(key, json.dumps(score), ex=settings.prediction_ttl)
                await pipeline.execute()

        await self._guard(write)

    async def _guard(self, action):
        """Run a Redis action. None if it fails or Redis had a problem a moment ago."""
        if time.monotonic() < self._paused_until:
            return None
        try:
            async with asyncio.timeout(2 * TIMEOUT):
                return await action()
        except (redis.RedisError, OSError, TimeoutError):
            self._paused_until = time.monotonic() + PAUSE
            return None

    async def close(self) -> None:
        await self.client.aclose()
SOLUTION_EOF
}

deploy() {
cat > /app/foundry/api/health.py <<'SOLUTION_EOF'
"""Liveness and readiness."""

import tempfile

import redis
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from redis.backoff import NoBackoff
from redis.retry import Retry

from foundry.config import settings

router = APIRouter()

client = redis.Redis(
    host=settings.redis_host,
    port=settings.redis_port,
    socket_connect_timeout=1,
    socket_timeout=1,
    retry=Retry(NoBackoff(), 0),
)


def check_redis() -> str:
    try:
        client.ping()
    except redis.RedisError as error:
        return f"unavailable: {type(error).__name__}"
    return "ok"


def check_registry() -> str:
    try:
        settings.registry_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=settings.registry_dir):
            pass
    except OSError as error:
        return f"unavailable: {type(error).__name__}"
    return "ok"


@router.get("/healthz")
async def healthz():
    return {"status": "ok"}


@router.get("/readyz")
def readyz():
    checks = {"redis": check_redis(), "registry": check_registry()}
    if all(value == "ok" for value in checks.values()):
        return {"status": "ok", "checks": checks}
    return JSONResponse({"status": "unavailable", "checks": checks}, status_code=503)
SOLUTION_EOF
cat > /app/deploy/supervisor.py <<'SOLUTION_EOF'
"""Starts, watches and stops the processes of the platform: supervisor.py start|stop|run

`start` launches `run` in the background and waits until the platform is ready. `run` holds a lock
on run/supervisor.lock for as long as it lives. The lock, not a pid file, says whether the platform
is running, so files left over from a crash mean nothing.
"""

import fcntl
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
MARK = "FOUNDRY_RUN_DIR"  # in the environment of every process we start


def load_environment() -> None:
    for line in (APP / "deploy/foundry.env").read_text().splitlines():
        name, separator, value = line.strip().partition("=")
        if separator and not name.startswith("#"):
            os.environ.setdefault(name.strip(), value.strip())


load_environment()
DATA = Path(os.environ["DATA_DIR"])
RUN = DATA / "run"
LOGS = DATA / "logs"
LOCK = RUN / "supervisor.lock"
API_PORT = os.environ["API_PORT"]
REDIS_PORT = os.environ["REDIS_PORT"]


def alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def our_pids() -> list[int]:
    """Processes started by a supervisor of this data directory, whatever became of it."""
    mark = f"{MARK}={RUN}".encode()
    pids = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdecimal() and int(entry.name) != os.getpid():
            try:
                if mark in (entry / "environ").read_bytes().split(b"\0"):
                    pids.append(int(entry.name))
            except OSError:
                pass
    return [pid for pid in pids if alive(pid)]


def send(pid: int, number: int) -> None:
    try:
        os.kill(pid, number)
    except ProcessLookupError:
        pass


def wait_until(condition, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.1)
    return True


def lock_supervisor():
    """The lock file, or None if a supervisor is running."""
    RUN.mkdir(parents=True, exist_ok=True)
    file = open(LOCK, "a+")
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        file.close()
        return None
    return file


def is_running() -> bool:
    lock = lock_supervisor()
    if lock is None:
        return True
    lock.close()
    return False


def ready() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{API_PORT}/readyz", timeout=4) as response:
            return response.status == 200
    except (OSError, ValueError):
        return False


# --- run ---------------------------------------------------------------------------------


class Process:
    def __init__(self, name: str, command: list[str]):
        self.name = name
        self.command = command
        self.popen: subprocess.Popen | None = None
        self.started = float("-inf")

    @property
    def pid_file(self) -> Path:
        return RUN / f"{self.name}.pid"

    def running(self) -> bool:
        return self.popen is not None and self.popen.poll() is None

    def start(self) -> None:
        self.started = time.monotonic()
        with open(LOGS / f"{self.name}.log", "ab") as log:
            self.popen = subprocess.Popen(
                self.command, cwd=APP, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                env={**os.environ, MARK: str(RUN)}, start_new_session=True,
            )
        temporary = self.pid_file.with_suffix(".tmp")
        temporary.write_text(f"{self.popen.pid}\n")
        os.replace(temporary, self.pid_file)


def stop_all(processes: list[Process], timeout: float) -> None:
    for process in processes:
        if process.running():
            process.popen.terminate()
    if not wait_until(lambda: not any(p.running() for p in processes), timeout):
        for process in processes:
            if process.running():
                process.popen.kill()
    for process in processes:
        if process.popen is not None:
            process.popen.wait()
        process.pid_file.unlink(missing_ok=True)


def redis_answers() -> bool:
    command = ["redis-cli", "-p", REDIS_PORT, "ping"]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=2)
    except subprocess.TimeoutExpired:
        return False
    return done.stdout.strip() == "PONG"


def run() -> int:
    lock = lock_supervisor()
    if lock is None:
        return 1
    lock.truncate(0)
    lock.write(str(os.getpid()))
    lock.flush()

    stopping = []
    signal.signal(signal.SIGTERM, lambda *_: stopping.append(True))
    for folder in (LOGS, DATA / "redis"):
        folder.mkdir(parents=True, exist_ok=True)
    for file in RUN.glob("*.pid"):
        file.unlink()

    server = Process("redis", [
        "redis-server", "--port", REDIS_PORT, "--bind", "127.0.0.1",
        "--dir", str(DATA / "redis"), "--appendonly", "yes", "--save", "",
    ])
    api = Process("api", [
        "python3", "-m", "uvicorn", "foundry.api.main:app", "--host", "0.0.0.0",
        "--port", API_PORT, "--timeout-graceful-shutdown", "5",
    ])
    workers = [
        Process(f"worker-{number}", ["python3", "-m", "foundry.jobs.worker"])
        for number in range(1, int(os.environ["WORKERS"]) + 1)
    ]

    server.start()
    wait_until(lambda: stopping or redis_answers() or not server.running(), 10)
    while not stopping:
        for process in (server, api, *workers):
            # At most one start per second, for a process that dies at once.
            if not process.running() and time.monotonic() - process.started > 1:
                process.start()
        time.sleep(0.2)
    stop_all([api, *workers], 10)
    stop_all([server], 5)
    return 0


# --- start and stop ----------------------------------------------------------------------


def start() -> int:
    timeout = float(os.environ["START_TIMEOUT"])
    if is_running():
        print("already running")
        return 0
    LOGS.mkdir(parents=True, exist_ok=True)
    remove_leftovers()
    with open(LOGS / "supervisor.log", "ab") as log:
        subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "run"], cwd=APP,
            stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            env={**os.environ, MARK: str(RUN)}, start_new_session=True,
        )

    names = ["redis", "api", *(f"worker-{n}" for n in range(1, int(os.environ["WORKERS"]) + 1))]
    pids = []

    def settled() -> bool:
        """Ready, with every process running and the same as a second ago."""
        nonlocal pids
        try:
            now = [int((RUN / f"{name}.pid").read_text()) for name in names]
        except (OSError, ValueError):
            return False
        stable, pids = now == pids and all(map(alive, now)), now
        if not stable:
            time.sleep(1.2)
        return stable and ready()

    if wait_until(settled, timeout):
        print("started")
        return 0
    print(f"not ready after {timeout:g} seconds, see {LOGS}", file=sys.stderr)
    stop()
    return 1


def remove_leftovers() -> None:
    """Kill what a supervisor that is gone has left behind."""
    for pid in our_pids():
        send(pid, signal.SIGKILL)
    wait_until(lambda: not our_pids(), 5)


def stop() -> int:
    if is_running():
        try:
            send(int(LOCK.read_text()), signal.SIGTERM)
        except ValueError:
            pass
        wait_until(lambda: not is_running(), 17)
    remove_leftovers()
    for file in RUN.glob("*.pid"):
        file.unlink(missing_ok=True)
    print("stopped")
    return 0


if __name__ == "__main__":
    sys.exit({"start": start, "stop": stop, "run": run}[sys.argv[1]]())
SOLUTION_EOF
cat > /app/deploy/start.sh <<'SOLUTION_EOF'
#!/bin/bash
# Start Redis, the API and the workers. See docs/DEPLOY.md.
cd "$(dirname "$0")/.." || exit 1
exec python3 deploy/supervisor.py start
SOLUTION_EOF
cat > /app/deploy/stop.sh <<'SOLUTION_EOF'
#!/bin/bash
# Stop everything that start.sh started. See docs/DEPLOY.md.
cd "$(dirname "$0")/.." || exit 1
exec python3 deploy/supervisor.py stop
SOLUTION_EOF
chmod +x /app/deploy/start.sh /app/deploy/stop.sh
}

if [ $# -eq 0 ]; then set -- training registry jobs serving cache deploy; fi
for milestone in "$@"; do "$milestone"; done
