"""Stands in for the scheduler and the kubelet: runs the pods of the cluster as processes on this machine.

python cluster/node.py --slots 4

- A pod needs one slot. Without a free slot it gets the condition PodScheduled=False with the reason Unschedulable.
- Images are ignored: the command of the first container runs in /app. The output is in /tmp/node/<namespace>-<pod>.log.
- A claim that is mounted at /checkpoints is the folder /tmp/node/claims/<namespace>-<claim>; the path is replaced in
  the command. Other volumes do not work.
- Every pod has an address in 127.0.0.0/8. There is no DNS, so MASTER_ADDR is replaced by the address of the pod
  that it names, if there is a headless Service with publishNotReadyAddresses that selects it.
"""

import argparse
import datetime
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, "/app")
from controller.kube import ApiError, Kube, path  # noqa: E402

HOME = Path("/tmp/node")


def now() -> str:
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Node:
    def __init__(self, kube: Kube, slots: int):
        self.kube, self.slots = kube, slots
        self.running = {}                           # uid -> (process, address)
        self.next_address = 2

    def patch_status(self, pod, **status) -> None:
        meta = pod["metadata"]
        self.kube.merge(path("/api/v1", meta["namespace"], "pods", meta["name"], "status"), {"status": status})

    def conditions(self, pod, **values) -> list[dict]:
        old = {c["type"]: c for c in pod.get("status", {}).get("conditions", [])}
        for kind, (value, reason) in values.items():
            if old.get(kind, {}).get("status") != value:
                old[kind] = {"type": kind, "status": value, "reason": reason, "lastTransitionTime": now()}
        return list(old.values())

    def look(self) -> None:
        pods = self.kube.list("/api/v1/pods")["items"]
        known = {pod["metadata"]["uid"] for pod in pods}
        for uid in set(self.running) - known:       # deleted by force
            self.running.pop(uid)[0].kill()
        for pod in pods:
            try:
                self.look_at(pod, pods)
            except ApiError as error:
                print(f"{pod['metadata']['name']}: {error}", file=sys.stderr)

    def look_at(self, pod, pods) -> None:
        meta, uid = pod["metadata"], pod["metadata"]["uid"]
        phase = pod["status"].get("phase", "Pending")
        if "deletionTimestamp" in meta:
            self.end(pod)
        elif uid in self.running:
            process, address = self.running[uid]
            code = process.poll()
            if code is not None:
                del self.running[uid]
                print(f"{meta['name']} ended with {code}")
                self.patch_status(pod, phase="Failed" if code else "Succeeded",
                                  conditions=self.conditions(pod, Ready=("False", "PodCompleted")))
        elif phase == "Running":                    # from an earlier node.py
            self.patch_status(pod, phase="Failed", reason="NodeLost",
                              conditions=self.conditions(pod, DisruptionTarget=("True", "NodeLost")))
        elif phase == "Pending":
            used = sum(1 for p in pods if p["spec"].get("nodeName") and p["status"].get("phase") in ("Pending", "Running"))
            if pod["spec"].get("nodeName"):
                self.start(pod, pods)
            elif used < self.slots:
                binding = {"apiVersion": "v1", "kind": "Binding", "metadata": {"name": meta["name"]},
                           "target": {"apiVersion": "v1", "kind": "Node", "name": "here"}}
                self.kube.create(path("/api/v1", meta["namespace"], "pods", meta["name"], "binding"), binding)
                pod["spec"]["nodeName"] = "here"
            elif not any(c["type"] == "PodScheduled" for c in pod["status"].get("conditions", [])):
                self.patch_status(pod, conditions=self.conditions(pod, PodScheduled=("False", "Unschedulable")))

    def address_of(self, name: str, pods) -> str | None:
        """What the DNS of a cluster says about <hostname>.<subdomain>.<namespace>.svc."""
        try:
            host, subdomain, namespace, _ = name.split(".")
            service = self.kube.get(path("/api/v1", namespace, "services", subdomain))["spec"]
        except (ValueError, ApiError):
            return None
        if service.get("clusterIP") != "None" or not service.get("publishNotReadyAddresses"):
            return None
        for pod in pods:
            labels = pod["metadata"].get("labels", {})
            if (pod["metadata"]["namespace"], pod["spec"].get("hostname"), pod["spec"].get("subdomain")) == (
                namespace, host, subdomain
            ) and service.get("selector", {}).items() <= labels.items():
                return pod["status"].get("podIP")
        return None

    def start(self, pod, pods) -> None:
        meta, spec = pod["metadata"], pod["spec"]
        if "podIP" not in pod["status"]:
            address = f"127.0.{self.next_address // 250}.{self.next_address % 250 + 1}"
            self.next_address += 1
            self.patch_status(pod, podIP=address, podIPs=[{"ip": address}])
            return
        container = spec["containers"][0]
        env = {item["name"]: item.get("value", "") for item in container.get("env", [])}
        if "MASTER_ADDR" in env:
            address = self.address_of(env["MASTER_ADDR"], pods)
            if address is None:
                return                              # the name is not known (yet)
            env["MASTER_ADDR"] = address
        command = container["command"] + container.get("args", [])
        for volume in spec.get("volumes", []):
            if "persistentVolumeClaim" in volume:
                folder = HOME / "claims" / f"{meta['namespace']}-{volume['persistentVolumeClaim']['claimName']}"
                folder.mkdir(parents=True, exist_ok=True)
                for mount in container.get("volumeMounts", []):
                    if mount["name"] == volume["name"]:
                        command = [part.replace(mount["mountPath"], str(folder)) for part in command]
        HOME.mkdir(exist_ok=True)
        with open(HOME / f"{meta['namespace']}-{meta['name']}.log", "ab") as log:
            process = subprocess.Popen(command, cwd="/app", env={**os.environ, **env}, stdout=log, stderr=log,
                                       start_new_session=True)
        self.running[meta["uid"]] = (process, pod["status"]["podIP"])
        print(f"{meta['name']} started")
        self.patch_status(pod, phase="Running", conditions=self.conditions(
            pod, PodScheduled=("True", ""), Ready=("True", "")))

    def end(self, pod) -> None:
        """SIGTERM, then SIGKILL after the grace period. The pod is gone when its process is."""
        meta, uid = pod["metadata"], pod["metadata"]["uid"]
        if uid in self.running:
            process, _ = self.running[uid]
            if process.poll() is None:
                deadline = datetime.datetime.fromisoformat(meta["deletionTimestamp"])
                late = datetime.datetime.now(datetime.UTC) >= deadline
                os.killpg(process.pid, signal.SIGKILL if late else signal.SIGTERM)
                return
            del self.running[uid]
        self.kube.delete(path("/api/v1", meta["namespace"], "pods", meta["name"]), grace=0)


def main() -> None:
    parser = argparse.ArgumentParser(prog="cluster/node.py")
    parser.add_argument("--slots", type=int, default=4)
    node = Node(Kube(), parser.parse_args().slots)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        while True:
            try:
                node.look()
            except Exception as error:              # the API server is away for a moment
                print(repr(error), file=sys.stderr)
            time.sleep(0.3)
    finally:
        for process, _ in node.running.values():
            process.kill()


if __name__ == "__main__":
    main()
