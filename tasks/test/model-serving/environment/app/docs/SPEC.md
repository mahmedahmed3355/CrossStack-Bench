# model-serving specification

This document is the reference for how the service must behave. It classifies windows of
vibration readings with a small PyTorch model, on the CPU.

## Run

`python -m uvicorn serving.main:app --host 0.0.0.0 --port 8000`, from `/app`. The environment
variable `MODEL_PATH` names the weights file (default `/app/model/classifier.pt`).

## API

| Request | Body | Response |
| --- | --- | --- |
| `GET /health` | | `{"status": "ok"}` |
| `POST /predict` | `{"readings": [[...], ...]}` | one prediction |
| `POST /predict/batch` | `{"items": [{"readings": [[...], ...]}, ...]}` | `{"predictions": [...]}` |

- `readings` is one window: a list of steps, each a list of 6 numbers.
- A prediction is `{"label": "<name>", "probabilities": [...]}`. The probabilities are the
  softmax of the model output, in the order of `labels` in the weights file, and `label` is the
  one with the highest probability.

## Inference

- The weights file is a dictionary with `state_dict`, `mean`, `std` and `labels`.
- Every feature is standardized with the training statistics from the weights file:
  `(value - mean) / std`. Nothing is estimated from the request.
- The model runs in evaluation mode, so the same request always gets the same prediction.
- No autograd graph is built while serving.

## Batches

- `predictions[i]` belongs to `items[i]`.
- An item gets the same prediction in a batch as it gets alone from `/predict` (up to float
  rounding), whatever the other items and their lengths are. Padding never influences a result.
- A batch goes through the model in one forward pass, not one pass per item.

## Requests and limits

Any request that breaks one of these rules gets status 422, for `/predict` and for every item of
`/predict/batch`. It never causes a 5xx response, and the service keeps running.

- The body is valid JSON with the fields above.
- A window has 1 to 512 steps, and each step has exactly 6 values.
- Values are finite JSON numbers. Numeric strings such as `"1.5"` and `null` are rejected, and so
  are numbers that overflow to infinity, such as `1e999`.
- A batch has 1 to 64 items. One invalid item rejects the whole batch.

## Model loading

The weights file is read once, at startup, before the service answers its first request. Requests
never read it again: the service keeps answering when the file is replaced or removed, and a new
file is picked up by a restart.
