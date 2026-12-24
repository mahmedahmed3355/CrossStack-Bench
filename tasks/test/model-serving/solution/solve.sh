#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
#
# One function per milestone. A test task has no solution/steps/, so no training variants can be
# made from it. Without arguments every milestone is applied, in order; to apply only some of
# them: solve.sh inference batching
set -e

inference() {
cat > /app/serving/model.py <<'EOF'
"""The vibration classifier and its weights file."""

from dataclasses import dataclass

import torch
from torch import nn

NUM_FEATURES = 6


class Classifier(nn.Module):
    def __init__(self, num_classes: int, hidden: int = 32):
        super().__init__()
        self.conv = nn.Conv1d(NUM_FEATURES, hidden, kernel_size=3, padding=1)
        self.dense = nn.Linear(hidden, hidden)
        self.dropout = nn.Dropout(0.3)
        self.out = nn.Linear(hidden, num_classes)

    def forward(self, x: torch.Tensor, lengths: torch.Tensor | None = None) -> torch.Tensor:
        """Logits for a batch of windows shaped (batch, steps, features).

        `lengths` holds the real number of steps of each window; without it, every step counts.
        """
        h = torch.relu(self.conv(x.transpose(1, 2)))
        if lengths is None:
            pooled = h.mean(dim=2)
        else:
            mask = torch.arange(h.shape[2]) < lengths[:, None]
            pooled = (h * mask[:, None, :]).sum(dim=2) / lengths[:, None]
        return self.out(self.dropout(torch.relu(self.dense(pooled))))


@dataclass
class Bundle:
    """Everything stored in the weights file."""

    model: Classifier
    mean: torch.Tensor
    std: torch.Tensor
    labels: list[str]


def load_bundle(path: str) -> Bundle:
    saved = torch.load(path, map_location="cpu", weights_only=True)
    model = Classifier(num_classes=len(saved["labels"]))
    model.load_state_dict(saved["state_dict"])
    model.eval()
    return Bundle(model, saved["mean"], saved["std"], saved["labels"])
EOF
cat > /app/serving/preprocess.py <<'EOF'
"""Turning readings into model inputs."""

import torch


def to_tensor(readings: list[list[float]]) -> torch.Tensor:
    return torch.tensor(readings, dtype=torch.float32)


def normalize(x: torch.Tensor, bundle) -> torch.Tensor:
    """Standardize every feature. `x` is shaped (..., steps, features)."""
    return (x - bundle.mean) / bundle.std
EOF
cat > /app/serving/predict.py <<'EOF'
"""Running the model and shaping its output."""

import torch

from serving.preprocess import normalize, to_tensor


@torch.inference_mode()
def run(bundle, x: torch.Tensor, lengths: torch.Tensor | None = None) -> list[dict]:
    """One prediction per window of a normalized batch shaped (batch, steps, features)."""
    probabilities = torch.softmax(bundle.model(x, lengths), dim=1)
    return [
        {"label": bundle.labels[int(row.argmax())], "probabilities": row.tolist()}
        for row in probabilities
    ]


def predict_one(bundle, readings: list[list[float]]) -> dict:
    x = normalize(to_tensor(readings), bundle)
    return run(bundle, x[None])[0]
EOF
}

batching() {
cat > /app/serving/batching.py <<'EOF'
"""Predictions for several windows in one forward pass."""

import torch
from torch.nn.utils.rnn import pad_sequence

from serving.predict import run
from serving.preprocess import normalize, to_tensor


def predict_batch(bundle, windows: list[list[list[float]]]) -> list[dict]:
    """Predictions in the order of `windows`."""
    # Pad after normalizing: a zero step is then the same as the model's own zero padding.
    tensors = [normalize(to_tensor(readings), bundle) for readings in windows]
    lengths = torch.tensor([len(tensor) for tensor in tensors])
    return run(bundle, pad_sequence(tensors, batch_first=True), lengths)
EOF
}

api() {
cat > /app/serving/main.py <<'EOF'
"""HTTP routes of the classifier service."""

import os
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from serving.batching import predict_batch
from serving.model import NUM_FEATURES, load_bundle
from serving.predict import predict_one

MODEL_PATH = os.environ.get("MODEL_PATH", "/app/model/classifier.pt")
MAX_STEPS = 512
MAX_ITEMS = 64

Value = Annotated[float, Field(strict=True, allow_inf_nan=False)]
Step = Annotated[list[Value], Field(min_length=NUM_FEATURES, max_length=NUM_FEATURES)]


class Window(BaseModel):
    readings: list[Step] = Field(min_length=1, max_length=MAX_STEPS)


class Batch(BaseModel):
    items: list[Window] = Field(min_length=1, max_length=MAX_ITEMS)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.bundle = load_bundle(MODEL_PATH)
    yield


app = FastAPI(title="model-serving", lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, error: RequestValidationError):
    # Leave the input out: it can be huge, or hold an infinity that JSON cannot express.
    detail = [{key: e[key] for key in ("type", "loc", "msg")} for e in error.errors()[:20]]
    return JSONResponse({"detail": detail}, status_code=422)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/predict")
def predict(window: Window, request: Request):
    return predict_one(request.app.state.bundle, window.readings)


@app.post("/predict/batch")
def predict_many(batch: Batch, request: Request):
    windows = [item.readings for item in batch.items]
    return {"predictions": predict_batch(request.app.state.bundle, windows)}
EOF
}

if [ $# -eq 0 ]; then set -- inference batching api; fi
for milestone in "$@"; do "$milestone"; done
