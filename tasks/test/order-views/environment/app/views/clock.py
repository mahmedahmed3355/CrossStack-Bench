"""The only clock of the cache. Call clock.now() through the module, so tests can replace it. Do not change."""

import time


def now() -> float:
    return time.monotonic()
