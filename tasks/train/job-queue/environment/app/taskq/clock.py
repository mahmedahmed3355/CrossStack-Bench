"""The clock. Everything reads the time through here, so a test can control it.

A test sets `TASKQ_CLOCK_FILE` to a file that holds the current time in milliseconds, or
`TASKQ_NOW_MS` to a fixed value. With neither, the real wall clock is used.
"""

import os
import time
from pathlib import Path


def now_ms() -> int:
    path = os.environ.get("TASKQ_CLOCK_FILE")
    if path:
        return int(Path(path).read_text().strip())
    fixed = os.environ.get("TASKQ_NOW_MS")
    if fixed:
        return int(fixed)
    return int(time.time() * 1000)
