"""Makes /app/examples/payments.jsonl from FORGE_SEED: requests to fill the API with."""

import json
import os
import random

rng = random.Random(os.environ.get("FORGE_SEED", "0"))
target = "/app/examples/payments.jsonl"
# git keeps no empty folders, so the folder is made here.
os.makedirs(os.path.dirname(target), exist_ok=True)
os.chown(os.path.dirname(target), 1000, 1000)
with open(target, "w") as f:
    for number in range(rng.randint(45, 70)):
        payment = {
            "amount": rng.randint(100, 90_000),
            "currency": rng.choice(["EGP", "EUR", "USD"]),
            "description": f"order {rng.randint(1000, 9999)}",
        }
        f.write(json.dumps({"merchant": rng.choice(["shop", "cafe"]), "key": f"example-{number}", "payment": payment}) + "\n")
os.chown(target, 1000, 1000)
