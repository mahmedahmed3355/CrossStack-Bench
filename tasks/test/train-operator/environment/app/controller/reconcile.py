"""Brings one TrainingJob closer to what its spec asks for."""

import time

from controller import resources, sizing
from controller.kube import JOBS, ApiError, Kube, path
from controller.status import FINAL, compute


def own_pods(kube: Kube, job: dict) -> list[dict]:
    meta = job["metadata"]
    return kube.list(path("/api/v1", meta["namespace"], "pods"), {resources.LABEL_JOB: meta["name"]})["items"]


def round_of(pod: dict) -> int:
    return int(pod["metadata"]["labels"].get(resources.LABEL_ROUND, -1))


def phase(pod: dict) -> str:
    return pod.get("status", {}).get("phase", "Pending")


def load_state(job: dict) -> dict:
    status = job.get("status", {})
    workers = job["spec"]["workers"]
    return {
        "round": status.get("round", 0),
        "workers": status.get("workers", workers),
        "targetWorkers": status.get("targetWorkers", workers),
        "podsCreated": status.get("podsCreated", False),
        "restarts": status.get("restarts", 0),
    }


def next_round(state: dict, workers: int, target: int) -> None:
    state.update(round=state["round"] + 1, workers=workers, targetWorkers=target, podsCreated=False)


def decide(job: dict, state: dict, pods: list[dict], now: float) -> None:
    """Updates the state: does the round go on, is the job done, or is there a new round?"""
    spec = job["spec"]
    if state["podsCreated"]:
        phases = [phase(pod) for pod in pods]
        if phases.count("Succeeded") == state["workers"]:
            state["result"] = "Succeeded"
            return
        if "Failed" in phases:
            state["restarts"] += 1
            if state["restarts"] >= spec["backoffLimit"]:
                state["result"] = "Failed"
                return
            next_round(state, state["workers"], spec["workers"])
            return
    size = sizing.next_size(job, state, pods, now)
    if size is not None:
        next_round(state, size, spec["workers"])


def write_status(kube: Kube, job: dict, state: dict, pods: list[dict], now: float) -> dict:
    text = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    status = compute(job, state, pods, text)
    if status == job.get("status"):
        return job
    meta = job["metadata"]
    return kube.replace(path(JOBS, meta["namespace"], "trainingjobs", meta["name"], "status"), {**job, "status": status})


def delete_pod(kube: Kube, pod: dict) -> None:
    if "deletionTimestamp" in pod["metadata"]:
        return
    try:
        kube.delete(path("/api/v1", pod["metadata"]["namespace"], "pods", pod["metadata"]["name"]))
    except ApiError as error:
        if error.code != 404:
            raise


def ensure_service(kube: Kube, job: dict) -> None:
    namespace, name = job["metadata"]["namespace"], job["metadata"]["name"]
    try:
        kube.get(path("/api/v1", namespace, "services", name))
    except ApiError as error:
        if error.code != 404:
            raise
        kube.create(path("/api/v1", namespace, "services"), resources.service(job))


def reconcile(kube: Kube, job: dict) -> None:
    if job.get("status", {}).get("phase") in FINAL:
        return
    now = time.time()
    pods = own_pods(kube, job)
    state = load_state(job)
    decide(job, state, [pod for pod in pods if round_of(pod) == state["round"]], now)
    current = [pod for pod in pods if round_of(pod) == state["round"]]
    for pod in pods:
        if pod not in current:
            delete_pod(kube, pod)
    if state.get("result"):
        write_status(kube, job, state, current, now)
        return
    job = write_status(kube, job, state, current, now)
    ensure_service(kube, job)
    ranks = {pod["metadata"]["labels"].get(resources.LABEL_RANK) for pod in current}
    for rank in range(state["workers"]):
        if str(rank) not in ranks:
            body = resources.pod(job, state["round"], rank, state["workers"])
            current.append(kube.create(path("/api/v1", job["metadata"]["namespace"], "pods"), body))
    state["podsCreated"] = True
    write_status(kube, job, state, current, now)
