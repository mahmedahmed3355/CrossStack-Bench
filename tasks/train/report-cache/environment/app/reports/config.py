"""Settings, read from the environment."""

import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "/app/data"))
REDIS_PORT = int(os.environ.get("REDIS_PORT", "6379"))
CACHE_ENABLED = os.environ.get("CACHE_ENABLED", "1") != "0"

REGIONS = ("north", "south", "east", "west")
GROUPS = ("product", "channel", "month")
