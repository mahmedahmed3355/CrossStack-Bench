# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
"""A small next-token language model trained with the fused cross-entropy."""

import torch

from fusedxent import cross_entropy
from train.data import batches
from train.model import TinyLM


def train(config: dict) -> list[float]:
    """Train as docs/SPEC.md describes and return the loss of every step (as Python floats)."""
    torch.manual_seed(config["seed"])
    device = torch.device(config.get("device", "cuda"))
    model = TinyLM(config["vocab"], config["dim"]).to(device)
    optimizer = torch.optim.SGD(model.parameters(), lr=config["lr"])
    dtype = getattr(torch, config.get("logits_dtype", "float32"))
    pad = config["pad_id"]
    losses = []
    for tokens in batches(config, device):
        logits = model(tokens).to(dtype)                  # (batch, seq, vocab)
        inputs = logits[:, :-1].reshape(-1, logits.shape[-1])
        targets = tokens[:, 1:].reshape(-1)
        loss = cross_entropy(inputs, targets, ignore_index=pad)
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        optimizer.step()
        losses.append(float(loss))
    return losses
