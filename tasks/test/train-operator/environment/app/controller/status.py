"""What the status of a TrainingJob says, made from the state of the current round and its pods."""

FINAL = ("Succeeded", "Failed")


def phase_of(job: dict, state: dict, pods: list[dict]) -> str:
    if state.get("result"):
        return state["result"]
    phases = [pod.get("status", {}).get("phase", "Pending") for pod in pods]
    if "Running" in phases:
        return "Running"
    if "Succeeded" in phases:
        return "Succeeded"
    return "Pending"


def compute(job: dict, state: dict, pods: list[dict], now: str) -> dict:
    """The new status. `pods` are those of the current round, `now` is a time like 2026-01-31T12:00:00Z."""
    phase = phase_of(job, state, pods)
    return {
        "phase": phase,
        "round": state["round"],
        "workers": state["workers"],
        "targetWorkers": state["targetWorkers"],
        "podsCreated": state["podsCreated"],
        "restarts": state["restarts"],
        "readyWorkers": len(pods),
        "conditions": [{"type": phase, "status": "True", "reason": phase, "message": "", "lastTransitionTime": now}],
        "startTime": now,
    }
