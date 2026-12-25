"""Makes /app/examples/app.yaml from FORGE_SEED."""

import os
import random

rng = random.Random(os.environ.get("FORGE_SEED", "0"))
name = rng.choice(["shop", "blog", "search", "billing", "gallery"])
# git keeps no empty folders, so the folder is made here (the zip had it, the repository does not)
os.makedirs("/app/examples", exist_ok=True)
os.chown("/app/examples", 1000, 1000)
target = "/app/examples/app.yaml"
with open(target, "w") as f:
    f.write(f"""apiVersion: web.crossstack.dev/v1
kind: WebApp
metadata:
  name: {name}
  namespace: default
spec:
  replicas: {rng.randint(3, 6)}
  image: {name}:v{rng.randint(1, 9)}
  env:
    - {{name: GREETING, value: hello}}
  maxSurge: {rng.randint(1, 2)}
  maxUnavailable: {rng.randint(0, 1)}
""")
os.chown(target, 1000, 1000)
