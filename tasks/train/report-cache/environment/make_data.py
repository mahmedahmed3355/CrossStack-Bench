"""Makes the sales data from FORGE_SEED: one CSV file per region, and the exchange rates."""

import csv
import json
import os
import random
import sys
from pathlib import Path

REGIONS = ("north", "south", "east", "west")
PRODUCTS = ("lamp", "desk", "lamp,desk", "chair", "shelf", "rug")
CHANNELS = ("web", "shop", "phone")


def main(folder: Path, rows: int) -> None:
    rng = random.Random(int(os.environ.get("FORGE_SEED", "0")))
    folder.mkdir(parents=True, exist_ok=True)
    rates = {"USD": 1_000_000, "EUR": rng.randrange(850_000, 960_000),
             "EGP": rng.randrange(45_000_000, 52_000_000), "GBP": rng.randrange(740_000, 820_000)}
    (folder / "rates.json").write_text(json.dumps(rates, indent=2) + "\n")
    prices = {product: rng.randrange(900, 30_000) for product in PRODUCTS}
    for region in REGIONS:
        with open(folder / f"{region}.csv", "w", newline="") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(["id", "month", "product", "channel", "units", "cents"])
            for number in range(rng.randrange(rows * 3 // 4, rows)):
                product = rng.choice(PRODUCTS)
                units = rng.randrange(1, 9)
                cents = units * prices[product] * rng.randrange(80, 101) // 100
                month = f"2026-{rng.randrange(1, 13):02d}"
                writer.writerow([f"{region}-{number}", month, product, rng.choice(CHANNELS), units, cents])
    for path in (folder, *folder.iterdir()):
        os.chown(path, 1000, 1000)


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/app/data")
    main(target, int(sys.argv[2]) if len(sys.argv) > 2 else 300_000)
