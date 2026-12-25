"""Makes /app/data/changes from FORGE_SEED: a few segments of change events, delivered at least once and a
little out of order."""

import json
import os
import random
from pathlib import Path

rng = random.Random(int(os.environ.get("FORGE_SEED", "0")))
out = Path("/app/data/changes")
out.mkdir(parents=True, exist_ok=True)
for old in out.glob("segment-*.jsonl"):
    old.unlink()
keys = [f"user-{n}" for n in range(40)]
events, lsn = [], 0
for _ in range(600):
    lsn += rng.randint(1, 3)
    key = rng.choice(keys)
    op = rng.choices(["insert", "update", "delete"], [3, 5, 1])[0]
    event = {"lsn": lsn, "table": "users", "op": op, "key": key}
    if op != "delete":
        event["row"] = {"name": key.title(), "plan": rng.choice(["free", "pro", "team"]), "seats": rng.randint(1, 50)}
    events.append(event)
delivered = []
for i, event in enumerate(events):
    delivered.append(event)
    if rng.random() < 0.08:
        delivered.append(rng.choice(events[max(0, i - 30):i + 1]))     # sent again, maybe late
for i in range(0, len(delivered) - 6, 6):
    window = delivered[i:i + 6]
    rng.shuffle(window)
    delivered[i:i + 6] = window
size = len(delivered) // 4 + 1
for n in range(4):
    part = delivered[n * size:(n + 1) * size]
    (out / f"segment-{n:05d}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in part))
for p in [out.parent, out, *out.iterdir()]:
    os.chown(p, 1000, 1000)
