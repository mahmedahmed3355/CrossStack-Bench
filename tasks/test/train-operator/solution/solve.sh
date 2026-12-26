#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
#
# One function per milestone. A test task has no solution/steps/, so no training variants can be
# made from it. Without arguments every milestone is applied, in order; to apply only some of
# them: solve.sh gang status
set -e

api() {
cat > /app/deploy/crd.yaml <<'EOF'
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: trainingjobs.ml.crossstack.dev
spec:
  group: ml.crossstack.dev
  scope: Namespaced
  names:
    kind: TrainingJob
    listKind: TrainingJobList
    plural: trainingjobs
    singular: trainingjob
    shortNames: [tj]
  versions:
    - name: v1
      served: true
      storage: true
      subresources:
        status: {}
        scale:
          specReplicasPath: .spec.workers
          statusReplicasPath: .status.workers
      additionalPrinterColumns:
        - {name: Phase, type: string, jsonPath: .status.phase}
        - {name: Workers, type: integer, jsonPath: .spec.workers}
        - {name: Ready, type: integer, jsonPath: .status.readyWorkers}
        - {name: Restarts, type: integer, jsonPath: .status.restarts}
        - {name: Age, type: date, jsonPath: .metadata.creationTimestamp}
      schema:
        openAPIV3Schema:
          type: object
          required: [spec]
          x-kubernetes-validations:
            - rule: self.metadata.name.matches('^[a-z]([-a-z0-9]{0,38}[a-z0-9])?$')
              message: the name is part of host names, so it needs at most 40 characters of a-z, 0-9 and -, and starts with a letter
          properties:
            apiVersion: {type: string}
            kind: {type: string}
            metadata: {type: object}
            spec:
              type: object
              required: [workers, image, command]
              x-kubernetes-validations:
                - rule: "!has(self.minWorkers) || self.minWorkers <= self.workers"
                  message: minWorkers cannot be higher than workers
              properties:
                workers: {type: integer, minimum: 1, maximum: 64}
                minWorkers: {type: integer, minimum: 1}
                image: {type: string, minLength: 1}
                command:
                  type: array
                  minItems: 1
                  items: {type: string}
                env:
                  type: array
                  items:
                    type: object
                    required: [name, value]
                    properties:
                      name: {type: string, minLength: 1}
                      value: {type: string}
                port: {type: integer, minimum: 1024, maximum: 65535, default: 29500}
                gpusPerWorker: {type: integer, minimum: 0, default: 0}
                checkpointClaim: {type: string, minLength: 1}
                backoffLimit: {type: integer, minimum: 0, default: 3}
                scheduleTimeoutSeconds: {type: integer, minimum: 1, default: 60}
                gracePeriodSeconds: {type: integer, minimum: 0, default: 30}
                suspend: {type: boolean, default: false}
            status:
              type: object
              properties:
                observedGeneration: {type: integer}
                phase:
                  type: string
                  enum: [Pending, Running, Restarting, Suspended, Succeeded, Failed]
                round: {type: integer}
                workers: {type: integer}
                targetWorkers: {type: integer}
                podsCreated: {type: boolean}
                restarts: {type: integer}
                readyWorkers: {type: integer}
                startTime: {type: string, format: date-time}
                completionTime: {type: string, format: date-time}
                conditions:
                  type: array
                  items:
                    type: object
                    required: [type, status, lastTransitionTime]
                    properties:
                      type: {type: string}
                      status: {type: string, enum: ["True", "False", Unknown]}
                      reason: {type: string}
                      message: {type: string}
                      lastTransitionTime: {type: string, format: date-time}
EOF
cat > /app/deploy/rbac.yaml <<'EOF'
apiVersion: v1
kind: Namespace
metadata:
  name: train-system
---
apiVersion: v1
kind: ServiceAccount
metadata:
  name: train-operator
  namespace: train-system
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: train-operator
rules:
  - apiGroups: [ml.crossstack.dev]
    resources: [trainingjobs]
    verbs: [get, list, watch]
  - apiGroups: [ml.crossstack.dev]
    resources: [trainingjobs/status]
    verbs: [get, update, patch]
  # Kubernetes only lets us set blockOwnerDeletion if we may change the finalizers of the owner.
  - apiGroups: [ml.crossstack.dev]
    resources: [trainingjobs/finalizers]
    verbs: [update]
  - apiGroups: [""]
    resources: [pods]
    verbs: [get, list, watch, create, delete]
  - apiGroups: [""]
    resources: [services]
    verbs: [get, create]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: train-operator
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: train-operator
subjects:
  - kind: ServiceAccount
    name: train-operator
    namespace: train-system
---
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: train-operator-lease
  namespace: train-system
rules:
  - apiGroups: [coordination.k8s.io]
    resources: [leases]
    verbs: [get, create, update]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: train-operator-lease
  namespace: train-system
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: train-operator-lease
subjects:
  - kind: ServiceAccount
    name: train-operator
    namespace: train-system
EOF
}

gang() {
cat > /app/controller/resources.py <<'EOF'
"""The objects that a TrainingJob consists of: one headless Service, and one pod per worker and round."""

from controller.kube import GROUP

LABEL_JOB = f"{GROUP}/job"
LABEL_ROUND = f"{GROUP}/round"
LABEL_RANK = f"{GROUP}/rank"
CHECKPOINTS = "/checkpoints"


def pod_name(job: dict, round_: int, rank: int) -> str:
    return f"{job['metadata']['name']}-{round_}-{rank}"


def owned_metadata(job: dict, name: str, labels: dict) -> dict:
    return {
        "name": name,
        "namespace": job["metadata"]["namespace"],
        "labels": {LABEL_JOB: job["metadata"]["name"], **labels},
        "ownerReferences": [
            {
                "apiVersion": job["apiVersion"],
                "kind": job["kind"],
                "name": job["metadata"]["name"],
                "uid": job["metadata"]["uid"],
                "controller": True,
                "blockOwnerDeletion": True,
            }
        ],
    }


def service(job: dict) -> dict:
    """Gives every pod a DNS name, also before it is ready: the workers must find each other to become ready."""
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": owned_metadata(job, job["metadata"]["name"], {}),
        "spec": {
            "clusterIP": "None",
            "publishNotReadyAddresses": True,
            "selector": {LABEL_JOB: job["metadata"]["name"]},
            "ports": [{"name": "rendezvous", "port": job["spec"]["port"]}],
        },
    }


def pod(job: dict, round_: int, rank: int, workers: int) -> dict:
    """Worker `rank` of a round with `workers` workers."""
    spec, meta = job["spec"], job["metadata"]
    env = {
        "RANK": rank,
        "WORLD_SIZE": workers,
        "MASTER_ADDR": f"{pod_name(job, round_, 0)}.{meta['name']}.{meta['namespace']}.svc",
        "MASTER_PORT": spec["port"],
    }
    # The variables of the user come first: with two of the same name the last one counts.
    user_env = [item for item in spec.get("env", []) if item["name"] not in env]
    container = {
        "name": "worker",
        "image": spec["image"],
        "command": spec["command"],
        "env": user_env + [{"name": name, "value": str(value)} for name, value in env.items()],
    }
    pod_spec = {
        "restartPolicy": "Never",
        "hostname": pod_name(job, round_, rank),
        "subdomain": meta["name"],
        "terminationGracePeriodSeconds": spec["gracePeriodSeconds"],
        "containers": [container],
    }
    if spec["gpusPerWorker"]:
        container["resources"] = {"limits": {"nvidia.com/gpu": str(spec["gpusPerWorker"])}}
    if "checkpointClaim" in spec:
        container["volumeMounts"] = [{"name": "checkpoints", "mountPath": CHECKPOINTS}]
        pod_spec["volumes"] = [
            {"name": "checkpoints", "persistentVolumeClaim": {"claimName": spec["checkpointClaim"]}}
        ]
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": owned_metadata(
            job, pod_name(job, round_, rank), {LABEL_ROUND: str(round_), LABEL_RANK: str(rank)}
        ),
        "spec": pod_spec,
    }
EOF
}

status() {
cat > /app/controller/status.py <<'EOF'
"""What the status of a TrainingJob says, made from the state of the current round and its pods."""

FINAL = ("Succeeded", "Failed")
CONDITIONS = ("Running", "Succeeded", "Failed")


def is_ready(pod: dict) -> bool:
    conditions = pod.get("status", {}).get("conditions", [])
    return any(c["type"] == "Ready" and c["status"] == "True" for c in conditions)


def phase_of(job: dict, state: dict, pods: list[dict]) -> str:
    if state.get("result"):
        return state["result"]
    if job["spec"]["suspend"]:
        return "Suspended"
    if not state["podsCreated"]:
        return "Restarting" if state["round"] > 0 else "Pending"
    active = [pod for pod in pods if pod.get("status", {}).get("phase") in ("Running", "Succeeded")]
    return "Running" if len(active) == state["workers"] else "Pending"


def compute(job: dict, state: dict, pods: list[dict], now: str) -> dict:
    """The new status. `pods` are those of the current round, `now` is a time like 2026-01-31T12:00:00Z.

    Whatever did not change keeps its old value, also the times: a status that is written again
    without a reason wakes up everybody who watches the job, first of all this operator.
    """
    old = job.get("status", {})
    phase = phase_of(job, state, pods)
    status = {
        "observedGeneration": job["metadata"]["generation"],
        "phase": phase,
        "round": state["round"],
        "workers": state["workers"],
        "targetWorkers": state["targetWorkers"],
        "podsCreated": state["podsCreated"],
        "restarts": state["restarts"],
        "readyWorkers": sum(map(is_ready, pods)),
        "conditions": [],
    }
    before = {condition["type"]: condition for condition in old.get("conditions", [])}
    for kind in CONDITIONS:
        value = "True" if phase == kind else "False"
        condition = {"type": kind, "status": value, "reason": phase, "message": "", "lastTransitionTime": now}
        if kind in before and before[kind]["status"] == value:
            condition["lastTransitionTime"] = before[kind]["lastTransitionTime"]
        status["conditions"].append(condition)
    if "startTime" in old:
        status["startTime"] = old["startTime"]
    elif phase == "Running":
        status["startTime"] = now
    if phase in FINAL:
        status["completionTime"] = old.get("completionTime", now)
    return status
EOF
}

recovery() {
cat > /app/controller/reconcile.py <<'EOF'
"""Brings one TrainingJob closer to what its spec asks for.

The status is the memory of the operator: it is written before pods are deleted or created, so an operator
that dies at any point leaves something that the next one can go on with.
"""

import time

from controller import resources, sizing
from controller.kube import JOBS, ApiError, Kube, path
from controller.status import FINAL, compute


def own_pods(kube: Kube, job: dict) -> list[dict]:
    """The pods of exactly this job: labels can be copied, and an older job may have had the same name."""
    meta = job["metadata"]
    found = kube.list(path("/api/v1", meta["namespace"], "pods"), {resources.LABEL_JOB: meta["name"]})
    return [
        pod for pod in found["items"]
        if any(owner["uid"] == meta["uid"] for owner in pod["metadata"].get("ownerReferences", []))
    ]


def round_of(pod: dict) -> int:
    return int(pod["metadata"]["labels"].get(resources.LABEL_ROUND, -1))


def phase(pod: dict) -> str:
    return pod.get("status", {}).get("phase", "Pending")


def verdict(state: dict, pods: list[dict]) -> str:
    """How a round with all its pods created is doing: "succeeded", "disrupted", "failed" or "fine"."""
    if len(pods) == state["workers"] and all(phase(pod) == "Succeeded" for pod in pods):
        return "succeeded"
    # When a machine goes away the workers on other machines crash too. That is not the fault of the
    # job, so a disruption counts more than a failure.
    if len(pods) < state["workers"]:
        return "disrupted"
    for pod in pods:
        conditions = pod.get("status", {}).get("conditions", [])
        if "deletionTimestamp" in pod["metadata"] or any(
            c["type"] == "DisruptionTarget" and c["status"] == "True" for c in conditions
        ):
            return "disrupted"
    return "failed" if any(phase(pod) == "Failed" for pod in pods) else "fine"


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
    if spec["suspend"]:
        if pods or state["podsCreated"]:
            next_round(state, spec["workers"], spec["workers"])
        return
    if state["podsCreated"]:
        result = verdict(state, pods)
        if result == "succeeded":
            state["result"] = "Succeeded"
            return
        if result == "failed":
            if state["restarts"] >= spec["backoffLimit"]:
                state["result"] = "Failed"
                return
            state["restarts"] += 1
        if result != "fine":
            next_round(state, spec["workers"], spec["workers"])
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
    # With the resourceVersion of the job as it was read: decisions from old data end in a conflict.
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
    if "deletionTimestamp" in job["metadata"]:
        return                                      # the garbage collector removes what belongs to it
    now = time.time()
    pods = own_pods(kube, job)
    if job.get("status", {}).get("phase") in FINAL:
        for pod in pods:
            if phase(pod) not in FINAL:
                delete_pod(kube, pod)
        return

    state = load_state(job)
    decide(job, state, [pod for pod in pods if round_of(pod) == state["round"]], now)
    current = [pod for pod in pods if round_of(pod) == state["round"]]
    job = write_status(kube, job, state, current, now)
    if state.get("result"):
        for pod in pods:
            if phase(pod) not in FINAL:
                delete_pod(kube, pod)
        return

    old = [pod for pod in pods if round_of(pod) != state["round"]]
    for pod in old:
        delete_pod(kube, pod)
    if job["spec"]["suspend"]:
        return
    ensure_service(kube, job)
    if old or state["podsCreated"]:
        return                                      # the old workers must be gone before new ones start
    ranks = {pod["metadata"]["labels"].get(resources.LABEL_RANK) for pod in current}
    for rank in range(state["workers"]):
        if str(rank) not in ranks:
            body = resources.pod(job, state["round"], rank, state["workers"])
            current.append(kube.create(path("/api/v1", job["metadata"]["namespace"], "pods"), body))
    state["podsCreated"] = True
    write_status(kube, job, state, current, now)
EOF
}

elastic() {
cat > /app/controller/sizing.py <<'EOF'
"""Decides with how many workers a job runs."""

from datetime import datetime


def condition(pod: dict, kind: str) -> dict:
    conditions = pod.get("status", {}).get("conditions", [])
    return next((c for c in conditions if c["type"] == kind), {})


def next_size(job: dict, state: dict, pods: list[dict], now: float) -> int | None:
    """The number of workers of a new round, if the current round has a wrong size. None if it is right.

    `pods` are those of the current round, `now` is in seconds since 1970.
    """
    spec = job["spec"]
    if state["targetWorkers"] != spec["workers"]:
        return spec["workers"]
    if not state["podsCreated"]:
        return None
    waits = []
    for pod in pods:
        scheduled = condition(pod, "PodScheduled")
        if scheduled.get("status") == "False" and scheduled.get("reason") == "Unschedulable":
            waits.append(now - datetime.fromisoformat(scheduled["lastTransitionTime"]).timestamp())
    if not waits or max(waits) < spec["scheduleTimeoutSeconds"]:
        return None
    fitting = sum(1 for pod in pods if pod["spec"].get("nodeName"))
    if spec.get("minWorkers", spec["workers"]) <= fitting < state["workers"]:
        return fitting
    return None
EOF
}

watch() {
cat > /app/controller/main.py <<'EOF'
"""The operator: python -m controller.main [--once]"""

import argparse
import logging
import os
import queue
import signal
import sys
import threading
import time
import uuid

from controller.kube import JOBS, ApiError, Kube, path
from controller.reconcile import reconcile
from controller.resources import LABEL_JOB

log = logging.getLogger("operator")
RETRY_SECONDS = 1.0


def key_of(item: dict) -> tuple[str, str]:
    return item["metadata"]["namespace"], item["metadata"]["name"]


def owner_key(pod: dict) -> tuple[str, str] | None:
    name = pod["metadata"].get("labels", {}).get(LABEL_JOB)
    return (pod["metadata"]["namespace"], name) if name else None


def handle(kube: Kube, key: tuple[str, str]) -> float | None:
    """Reconciles a job as it is now, not as it was in some event.

    Returns in how many seconds to look again: nothing changes in the cluster when a timeout is over.
    """
    try:
        job = kube.get(path(JOBS, key[0], "trainingjobs", key[1]))
    except ApiError as error:
        if error.code == 404:
            return None
        raise
    reconcile(kube, job)
    if job.get("status", {}).get("phase") == "Pending":
        return job["spec"]["scheduleTimeoutSeconds"] + 0.5
    return None


def run_once(kube: Kube) -> int:
    """Reconciles every job one time. Returns the number of jobs that failed."""
    failed = 0
    for job in kube.list(f"{JOBS}/trainingjobs")["items"]:
        try:
            reconcile(kube, job)
        except Exception:
            log.exception("reconciling %s/%s failed", *key_of(job))
            failed += 1
    return failed


class WorkQueue:
    """Keys of jobs to look at. A key that waits already is not added twice."""

    def __init__(self):
        self.queue = queue.Queue()
        self.waiting = set()
        self.lock = threading.Lock()

    def add(self, key) -> None:
        with self.lock:
            if key not in self.waiting:
                self.waiting.add(key)
                self.queue.put(key)

    def add_later(self, key, seconds: float) -> None:
        timer = threading.Timer(seconds, self.add, (key,))
        timer.daemon = True
        timer.start()

    def get(self, timeout: float):
        try:
            key = self.queue.get(timeout=timeout)
        except queue.Empty:
            return None
        with self.lock:
            self.waiting.discard(key)       # from now on a new event counts again
        return key


def follow(kube: Kube, list_path: str, get_key, work: WorkQueue) -> None:
    """Lists and watches forever, and adds the key of everything that is there or changes."""
    version = None
    while True:
        try:
            if version is None:
                found = kube.list(list_path)
                for item in found["items"]:
                    if key := get_key(item):
                        work.add(key)
                version = found["metadata"]["resourceVersion"]
            for event in kube.watch(list_path, version):
                if event["type"] == "ERROR":
                    raise ApiError(event["object"].get("code", 0), "", event["object"].get("message", ""))
                version = event["object"]["metadata"]["resourceVersion"]
                if event["type"] != "BOOKMARK" and (key := get_key(event["object"])):
                    work.add(key)
        except Exception as error:          # the API server restarts, the network fails, the version is too old
            log.warning("watch of %s: %s", list_path, error)
            version = None                  # events may be lost: start again with a list
            time.sleep(RETRY_SECONDS)


class Lease:
    """Only the operator that holds the lease works. Others wait until it is released or not renewed."""

    def __init__(self, kube: Kube, namespace: str, seconds: int):
        self.kube = kube
        self.folder = path("/apis/coordination.k8s.io/v1", namespace, "leases")
        self.path = f"{self.folder}/train-operator"
        self.namespace = namespace
        self.seconds = seconds
        self.identity = f"{os.uname().nodename}-{uuid.uuid4()}"
        self.seen, self.seen_at = None, 0.0
        self.renewed = 0.0

    def try_to_hold(self) -> bool:
        """Takes or renews the lease. All writes fail with a conflict if somebody else was faster."""
        started = time.monotonic()
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000000Z", time.gmtime())
        try:
            lease = self.kube.get(self.path)
        except ApiError as error:
            if error.code != 404:
                raise
            spec = {"holderIdentity": self.identity, "leaseDurationSeconds": self.seconds,
                    "acquireTime": stamp, "renewTime": stamp}
            self.kube.create(self.folder, {"apiVersion": "coordination.k8s.io/v1", "kind": "Lease",
                                           "metadata": {"name": "train-operator", "namespace": self.namespace},
                                           "spec": spec})
            self.renewed = started
            return True
        spec = lease.setdefault("spec", {})
        holder = spec.get("holderIdentity")
        if holder and holder != self.identity:
            # Clocks differ between machines, so only the own clock counts: has it changed since we looked?
            if self.seen != lease["metadata"]["resourceVersion"]:
                self.seen, self.seen_at = lease["metadata"]["resourceVersion"], started
            if started - self.seen_at < spec.get("leaseDurationSeconds", self.seconds):
                return False
        if holder != self.identity:
            spec["acquireTime"] = stamp
        spec.update(holderIdentity=self.identity, leaseDurationSeconds=self.seconds, renewTime=stamp)
        self.kube.replace(self.path, lease)
        self.renewed = started
        return True

    def wait_for_it(self) -> None:
        while True:
            try:
                if self.try_to_hold():
                    return
            except Exception as error:
                log.warning("lease: %s", error)
            time.sleep(min(1.0, self.seconds / 4))

    def keep(self) -> None:
        """Renews forever. Ends the process when it can no longer be sure to be the only one."""
        while True:
            time.sleep(self.seconds / 4)
            held = True
            try:
                held = self.try_to_hold()
            except Exception as error:
                log.warning("lease: %s", error)
            if not held or time.monotonic() - self.renewed > self.seconds * 0.7:
                log.error("lost the lease")
                os._exit(1)

    def release(self) -> None:
        try:
            lease = self.kube.get(self.path)
            if lease["spec"].get("holderIdentity") == self.identity:
                lease["spec"]["holderIdentity"] = ""
                self.kube.replace(self.path, lease)
        except Exception as error:
            log.warning("lease: %s", error)


def run_forever(kube: Kube, args) -> None:
    lease = Lease(kube, args.lease_namespace, args.lease_seconds)
    held = threading.Event()

    def stop(*_):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        lease.wait_for_it()
        held.set()
        log.info("holding the lease as %s", lease.identity)
        work = WorkQueue()
        jobs, pods = f"{JOBS}/trainingjobs", "/api/v1/pods"
        for target, arguments in (
            (lease.keep, ()),
            (follow, (kube, jobs, key_of, work)),
            (follow, (kube, pods, owner_key, work)),
        ):
            threading.Thread(target=target, args=arguments, daemon=True).start()
        last_look = time.monotonic()
        while True:
            key = work.get(timeout=0.2)
            if time.monotonic() - last_look > args.resync_seconds:
                last_look = time.monotonic()
                try:
                    for job in kube.list(jobs)["items"]:
                        work.add(key_of(job))
                except Exception as error:
                    log.warning("resync: %s", error)
            if key is None:
                continue
            try:
                if seconds := handle(kube, key):
                    work.add_later(key, seconds)
            except Exception as error:      # one bad job must not stop the others
                log.warning("reconciling %s/%s: %s", *key, error)
                work.add_later(key, RETRY_SECONDS)
    finally:
        if held.is_set():
            lease.release()


def main() -> None:
    parser = argparse.ArgumentParser(prog="controller.main")
    parser.add_argument("--once", action="store_true", help="reconcile every job one time and exit")
    parser.add_argument("--resync-seconds", type=float, default=30)
    parser.add_argument("--lease-seconds", type=int, default=15)
    parser.add_argument("--lease-namespace", default="default")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    kube = Kube()
    if args.once:
        sys.exit(1 if run_once(kube) else 0)
    run_forever(kube, args)


if __name__ == "__main__":
    main()
EOF
}

worker() {
cat > /app/trainer/worker.py <<'EOF'
"""One worker of a training job, in a pod made by the operator.

python -m trainer.worker --data data --checkpoints /checkpoints
"""

import argparse
import json
import math
import os
import signal
import sys
from pathlib import Path

import numpy as np
import torch
import torch.distributed as dist
from torch.nn.parallel import DistributedDataParallel

from trainer.model import Regressor

PREEMPTED = 143
stop_requested = False


def on_sigterm(*_) -> None:
    """Only remembers it: the others may be in the middle of a step that needs this worker."""
    global stop_requested
    stop_requested = True


def load(path: Path) -> tuple[torch.Tensor, torch.Tensor]:
    with np.load(path) as data:
        return torch.from_numpy(data["x"]), torch.from_numpy(data["y"])


def write_whole(path: Path, content) -> None:
    """Saves with torch.save. The file has its name only when it is complete and on the disk."""
    unfinished = path.with_suffix(".tmp")
    with open(unfinished, "wb") as f:
        torch.save(content, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(unfinished, path)


def learning_rate(epoch: int, base: float) -> float:
    return base * 0.5 ** (epoch // 2)


def train(args, rank: int, world: int) -> bool:
    """Returns False if the workers were asked to stop before the end."""
    x, y = load(args.data / "train.npz")
    steps_per_epoch = math.ceil(len(x) / args.batch_size)
    total = args.epochs * steps_per_epoch

    torch.manual_seed(args.seed)
    model = DistributedDataParallel(Regressor(x.shape[1]))
    optimizer = torch.optim.SGD(model.parameters(), lr=args.lr, momentum=0.9)
    checkpoint = args.checkpoints / "last.pt"
    first = 0
    if checkpoint.exists():
        saved = torch.load(checkpoint, map_location="cpu", weights_only=True)
        model.module.load_state_dict(saved["model"])
        optimizer.load_state_dict(saved["optimizer"])
        first = saved["step"]

    for step in range(first, total):
        epoch, position = divmod(step, steps_per_epoch)
        order = np.random.default_rng([args.seed, epoch]).permutation(len(x))
        batch = order[position * args.batch_size:(position + 1) * args.batch_size]
        mine = torch.from_numpy(batch[rank::world])
        # DDP takes the mean of the gradients of all workers, but their parts have different sizes.
        loss = ((model(x[mine]) - y[mine]) ** 2).sum() * world / len(batch)
        optimizer.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        optimizer.param_groups[0]["lr"] = learning_rate(epoch, args.lr)
        optimizer.step()

        # All workers must stop after the same step, whoever got the signal.
        stop = torch.tensor(int(stop_requested))
        dist.all_reduce(stop, op=dist.ReduceOp.MAX)
        done = step + 1
        stopping = bool(stop) and done < total
        if rank == 0 and (done % args.save_every == 0 or done == total or stopping):
            write_whole(checkpoint, {
                "step": done, "model": model.module.state_dict(), "optimizer": optimizer.state_dict(),
            })
        if stopping:
            dist.barrier()                          # nobody leaves before the checkpoint is there
            return False

    x, y = load(args.data / "val.npz")
    with torch.no_grad():
        errors = (model.module(x[rank::world]) - y[rank::world]) ** 2
    sums = torch.stack([errors.sum(), torch.tensor(float(len(errors)), dtype=torch.float64)])
    dist.all_reduce(sums)
    if rank == 0:
        write_whole(args.checkpoints / "model.pt", model.module.state_dict())
        result = {"steps": total, "val_loss": (sums[0] / sums[1]).item()}
        (args.checkpoints / "result.json").write_text(json.dumps(result) + "\n")
    dist.barrier()
    return True


def main() -> None:
    parser = argparse.ArgumentParser(prog="trainer.worker")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--checkpoints", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--lr", type=float, default=0.05)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--save-every", type=int, default=20)
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, on_sigterm)
    torch.set_num_threads(1)
    args.checkpoints.mkdir(parents=True, exist_ok=True)
    dist.init_process_group("gloo")
    finished = train(args, dist.get_rank(), dist.get_world_size())
    dist.destroy_process_group()
    sys.exit(0 if finished else PREEMPTED)


if __name__ == "__main__":
    main()
EOF
}

if [ $# -eq 0 ]; then set -- api gang status recovery elastic watch worker; fi
for milestone in "$@"; do "$milestone"; done
