"""Makes deploy/launcher.env from FORGE_SEED."""

import os
import random
from pathlib import Path

TARGET = Path("/app/deploy/launcher.env")


def main() -> None:
    rng = random.Random(int(os.environ.get("FORGE_SEED", "0")))
    values = {
        "SERVICE_PORT": rng.randrange(20_000, 32_000),
        "WORKERS": rng.randrange(2, 5),
        "LOAD_SECONDS": rng.choice(("1.5", "2", "2.5", "3")),
        "START_TIMEOUT": rng.randrange(9, 14),
        "STOP_TIMEOUT": rng.randrange(6, 10),
        "BACKOFF_MS": rng.randrange(300, 700, 50),
        "MAX_FAILURES": rng.randrange(3, 6),
        "FAILURE_WINDOW": 60,
    }
    TARGET.write_text("".join(f"{name}={value}\n" for name, value in values.items()))
    os.chown(TARGET, 1000, 1000)


if __name__ == "__main__":
    main()
