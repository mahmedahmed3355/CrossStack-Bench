#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
set -e
cat > /app/controller/rollout.py <<'EOF'
"""Replaces the pods of an old version step by step."""

import hashlib
import json

from controller import scaling


def is_ready(pod: dict) -> bool:
    conditions = pod.get("status", {}).get("conditions", [])
    return any(c["type"] == "Ready" and c["status"] == "True" for c in conditions)


def revision(app: dict) -> str:
    """The same for every app with the same pods, and another one as soon as the pods differ."""
    template = {"image": app["spec"]["image"], "env": app["spec"]["env"]}
    return hashlib.sha256(json.dumps(template, sort_keys=True).encode()).hexdigest()[:10]


def plan(app: dict, old: list[dict], new: list[dict]) -> tuple[int, list[dict]]:
    """How many new pods to create now, and which pods to delete now."""
    spec = app["spec"]
    room = spec["replicas"] + spec["maxSurge"] - len(old) - len(new)
    create = max(0, min(spec["replicas"] - len(new), room))

    # A pod that is not ready serves nobody. Of the ready ones only those can go that are more than we need.
    waiting = [pod for pod in old if not is_ready(pod)]
    ready = [pod for pod in old if is_ready(pod)]
    needed = spec["replicas"] - spec["maxUnavailable"]
    spare = len(ready) + sum(map(is_ready, new)) - needed
    delete = waiting + ready[:max(0, spare)]
    return create, delete + scaling.choose(new, max(0, len(new) - spec["replicas"]))
EOF
