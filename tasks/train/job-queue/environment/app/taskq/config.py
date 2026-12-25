"""Settings, read from the environment. See docs/OVERVIEW.md."""

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    segment_bytes: int
    lease_ms: int
    max_attempts: int
    retry_backoff_ms: int
    key_ttl_ms: int
    cache_ttl_ms: int
    drain_ms: int
    cursor_secret: str

    @property
    def store_dir(self) -> Path:
        return self.data_dir / "store"

    @property
    def keys_db(self) -> Path:
        return self.data_dir / "keys.db"

    @property
    def done_log(self) -> Path:
        return self.data_dir / "done.log"

    @property
    def health_file(self) -> Path:
        return self.data_dir / "health.json"


def load() -> Settings:
    env = os.environ.get
    return Settings(
        data_dir=Path(env("DATA_DIR", "/app/var")),
        segment_bytes=int(env("SEGMENT_BYTES", "1048576")),
        lease_ms=int(env("LEASE_MS", "30000")),
        max_attempts=int(env("MAX_ATTEMPTS", "5")),
        retry_backoff_ms=int(env("RETRY_BACKOFF_MS", "1000")),
        key_ttl_ms=int(env("KEY_TTL_MS", "86400000")),
        cache_ttl_ms=int(env("CACHE_TTL_MS", "5000")),
        drain_ms=int(env("DRAIN_MS", "25000")),
        cursor_secret=env("CURSOR_SECRET", "local-secret"),
    )


settings = load()
