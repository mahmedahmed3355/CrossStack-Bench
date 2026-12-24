"""Predictions for several windows in one forward pass."""

from torch.nn.utils.rnn import pad_sequence

from serving.predict import run
from serving.preprocess import normalize, to_tensor


def predict_batch(bundle, windows: list[list[list[float]]]) -> list[dict]:
    tensors = [to_tensor(readings) for readings in windows]
    tensors.sort(key=len, reverse=True)
    x = pad_sequence(tensors, batch_first=True)
    return run(bundle, normalize(x, bundle))
