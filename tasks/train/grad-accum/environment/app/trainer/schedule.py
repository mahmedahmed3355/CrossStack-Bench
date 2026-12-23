"""Learning rate schedules, as a function of the number of finished updates."""

import math

from torch.optim.lr_scheduler import LambdaLR


def build_scheduler(optimizer, config, total_updates: int) -> LambdaLR:
    warmup = config.warmup_updates
    floor = config.min_lr / config.lr

    def constant(step: int) -> float:
        return 1.0

    def warmup_cosine(step: int) -> float:
        if step < warmup:
            return step / warmup
        progress = min(1.0, step / total_updates)
        return floor + (1 - floor) * 0.5 * (1 + math.cos(math.pi * progress))

    schedules = {"constant": constant, "warmup_cosine": warmup_cosine}
    return LambdaLR(optimizer, schedules[config.schedule])
