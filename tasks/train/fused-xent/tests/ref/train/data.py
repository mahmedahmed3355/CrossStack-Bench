# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
"""Synthetic token batches (do not change)."""

import torch


def batches(config: dict, device: torch.device):
    """config["steps"] batches of shape (batch, seq_len). Each sequence has a random length between
    seq_len // 2 and seq_len and is padded at the end with config["pad_id"]."""
    generator = torch.Generator().manual_seed(config["data_seed"])
    vocab, pad, seq = config["vocab"], config["pad_id"], config["seq_len"]
    for _ in range(config["steps"]):
        tokens = torch.randint(0, vocab, (config["batch"], seq), generator=generator)
        tokens[tokens == pad] = (pad + 1) % vocab
        lengths = torch.randint(seq // 2, seq + 1, (config["batch"],), generator=generator)
        mask = torch.arange(seq)[None, :] >= lengths[:, None]
        tokens[mask] = pad
        yield tokens.to(device)
