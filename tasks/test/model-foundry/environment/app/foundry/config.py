"""Settings, read from the environment. See docs/OVERVIEW.md."""

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    registry_dir: Path
    runs_dir: Path
    redis_host: str
    redis_port: int
    api_port: int
    cache_enabled: bool
    prediction_ttl: int
    batch_window_ms: float
    max_batch_rows: int
    reload_seconds: float
    train_command: str
    job_lease_seconds: float
    job_backoff_seconds: float


def load() -> Settings:
    env = os.environ.get
    data_dir = Path(env("DATA_DIR", "/app/var"))
    return Settings(
        data_dir=data_dir,
        registry_dir=data_dir / "registry",
        runs_dir=data_dir / "runs",
        redis_host=env("REDIS_HOST", "127.0.0.1"),
        redis_port=int(env("REDIS_PORT", "6379")),
        api_port=int(env("API_PORT", "8000")),
        cache_enabled=env("CACHE_ENABLED", "1") != "0",
        prediction_ttl=int(env("PREDICTION_TTL", "300")),
        batch_window_ms=float(env("BATCH_WINDOW_MS", "10")),
        max_batch_rows=int(env("MAX_BATCH_ROWS", "64")),
        reload_seconds=float(env("RELOAD_SECONDS", "1")),
        train_command=env("TRAIN_COMMAND", "python3 -m foundry.training"),
        job_lease_seconds=float(env("JOB_LEASE_SECONDS", "15")),
        job_backoff_seconds=float(env("JOB_BACKOFF_SECONDS", "2")),
    )


settings = load()
