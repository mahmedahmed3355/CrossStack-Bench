"""The gateway's only clock. Every module calls clock.now() (through the module, so tests can replace it)."""

import time


def now() -> float:
    return time.monotonic()
