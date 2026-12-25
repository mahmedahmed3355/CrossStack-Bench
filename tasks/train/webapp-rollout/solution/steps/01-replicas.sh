#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
set -e
cat > /app/controller/scaling.py <<'EOF'
"""Which pods count, and which ones go when there are too many."""


def is_ready(pod: dict) -> bool:
    conditions = pod.get("status", {}).get("conditions", [])
    return any(c["type"] == "Ready" and c["status"] == "True" for c in conditions)


def pods_that_count(app: dict, pods: list[dict]) -> list[dict]:
    """The pods of this app that run or can still run. `pods` are all pods with the label of the app."""
    uid = app["metadata"]["uid"]
    return [
        pod for pod in pods
        if any(owner["uid"] == uid for owner in pod["metadata"].get("ownerReferences", []))
        and "deletionTimestamp" not in pod["metadata"]
        and pod.get("status", {}).get("phase") not in ("Failed", "Succeeded")
    ]


def choose(pods: list[dict], count: int) -> list[dict]:
    """The `count` pods that are missed the least: first those that are not ready, then the newest."""
    newest_first = sorted(pods, key=lambda pod: pod["metadata"]["creationTimestamp"], reverse=True)
    return sorted(newest_first, key=is_ready)[:count]
EOF
