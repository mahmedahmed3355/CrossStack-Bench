"""Makes /app/data/shards: uneven shards with repeated ids, newer versions and some broken lines."""

import json
import os
import random
from pathlib import Path

rng = random.Random(int(os.environ.get("FORGE_SEED", "0")))
out = Path("/app/data/shards")
out.mkdir(parents=True, exist_ok=True)
ids = [f"r{n:05d}" for n in range(900)]
sizes = [rng.randint(0, 260) for _ in range(11)]
for shard, size in enumerate(sizes):
    lines = []
    for _ in range(size):
        roll = rng.random()
        if roll < 0.03:
            lines.append(rng.choice(['{"id": "x", "version": 1', '{"id": "y", "version": 1, "features": [1, 2, NaN, 0], "label": 1}',
                                     '{"id": "z", "version": 1, "features": [1, 2, 3], "label": 0}', "not json",
                                     '{"id": "w", "version": 2, "features": [0, 0, 0, 0], "label": "1"}']))
            continue
        features = [round(rng.gauss(0, 1), 4) for _ in range(4)]
        z = 0.8 * features[0] - 1.3 * features[1] + 0.45 * features[2] + 2.1 * features[3] - 0.2 + rng.gauss(0, 1.2)
        lines.append(json.dumps({"id": rng.choice(ids), "version": rng.randint(1, 4), "features": features,
                                 "label": int(z > 0)}))
    text = "\n".join(lines) + ("\n" if lines and rng.random() < 0.7 else "")
    (out / f"part-{shard:05d}.jsonl").write_text(text)
for path in [out, *out.iterdir()]:
    os.chown(path, 1000, 1000)
