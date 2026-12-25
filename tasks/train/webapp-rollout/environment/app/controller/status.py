"""What the status of a WebApp says."""


def compute(app: dict, old: list[dict], new: list[dict], now: str) -> dict:
    """The new status, from the pods of old versions and of the current one. `now` is like 2026-01-31T12:00:00Z."""
    pods = old + new
    running = [pod for pod in pods if pod.get("status", {}).get("phase") == "Running"]
    available = len(running) == app["spec"]["replicas"]
    return {
        "replicas": len(pods),
        "updatedReplicas": len(pods),
        "readyReplicas": len(running),
        "conditions": [{"type": "Available", "status": str(available), "lastTransitionTime": now}],
    }
