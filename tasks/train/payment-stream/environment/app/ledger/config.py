"""Settings, read from the environment. See docs/OVERVIEW.md."""

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    partitions: int
    segment_bytes: int
    window_seconds: int
    allowed_lateness_seconds: int
    export_timezone: str
    export_rows_per_file: int
    cursor_secret: str
    rate_per_second: float
    rate_burst: int

    @property
    def replica_db(self) -> Path:
        return self.data_dir / "replica.db"

    @property
    def windows_db(self) -> Path:
        return self.data_dir / "windows.db"

    @property
    def api_db(self) -> Path:
        return self.data_dir / "api.db"

    @property
    def export_dir(self) -> Path:
        return self.data_dir / "exports"


def load() -> Settings:
    env = os.environ.get
    return Settings(
        data_dir=Path(env("DATA_DIR", "/app/var")),
        partitions=int(env("PARTITIONS", "4")),
        segment_bytes=int(env("SEGMENT_BYTES", "1048576")),
        window_seconds=int(env("WINDOW_SECONDS", "60")),
        allowed_lateness_seconds=int(env("ALLOWED_LATENESS_SECONDS", "30")),
        export_timezone=env("EXPORT_TIMEZONE", "Africa/Cairo"),
        export_rows_per_file=int(env("EXPORT_ROWS_PER_FILE", "10000")),
        cursor_secret=env("CURSOR_SECRET", "local-secret"),
        rate_per_second=float(env("RATE_PER_SECOND", "0")),
        rate_burst=int(env("RATE_BURST", "20")),
    )


settings = load()
