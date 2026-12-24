"""HTTP routes of the classifier service."""

import os

from fastapi import FastAPI, Request

from serving.batching import predict_batch
from serving.model import load_bundle
from serving.predict import predict_one

MODEL_PATH = os.environ.get("MODEL_PATH", "/app/model/classifier.pt")

app = FastAPI(title="model-serving")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/predict")
async def predict(request: Request):
    body = await request.json()
    bundle = load_bundle(MODEL_PATH)
    return predict_one(bundle, body["readings"])


@app.post("/predict/batch")
async def predict_many(request: Request):
    body = await request.json()
    bundle = load_bundle(MODEL_PATH)
    windows = [item["readings"] for item in body["items"]]
    return {"predictions": predict_batch(bundle, windows)}
