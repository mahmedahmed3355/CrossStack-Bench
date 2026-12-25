#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
set -e
cat > /app/controller/status.py <<'EOF'
"""What the status of a WebApp says."""


def is_ready(pod: dict) -> bool:
    conditions = pod.get("status", {}).get("conditions", [])
    return any(c["type"] == "Ready" and c["status"] == "True" for c in conditions)


def compute(app: dict, old: list[dict], new: list[dict], now: str) -> dict:
    """The new status, from the pods of old versions and of the current one. `now` is like 2026-01-31T12:00:00Z.

    Everything that did not change keeps its value, so that the status is only written when there is news.
    """
    spec = app["spec"]
    ready = sum(map(is_ready, old + new))
    ready_new = sum(map(is_ready, new))
    values = {
        "Available": ready >= spec["replicas"] - spec["maxUnavailable"],
        "Progressing": bool(old) or len(new) != spec["replicas"] or ready_new != spec["replicas"],
    }
    before = {c["type"]: c for c in app.get("status", {}).get("conditions", [])}
    conditions = []
    for kind, value in values.items():
        condition = {"type": kind, "status": str(value), "lastTransitionTime": now}
        if before.get(kind, {}).get("status") == condition["status"]:
            condition = before[kind]
        conditions.append(condition)
    return {
        "observedGeneration": app["metadata"]["generation"],
        "replicas": len(old) + len(new),
        "updatedReplicas": len(new),
        "readyReplicas": ready,
        "conditions": conditions,
    }
EOF
