"""Stands in for the scheduler and the kubelet: python cluster/kubelet.py

No container runs. Pods get a node and are Running and Ready about 2 seconds later, except when their image has "broken" in
its name: these run, but never become ready. A pod that is deleted needs about 2 seconds to stop.
"""

import sys
import time
from datetime import UTC, datetime

sys.path.insert(0, "/app")
from controller.kube import ApiError, Kube, path  # noqa: E402


def look_at(kube: Kube, pod: dict) -> None:
    meta = pod["metadata"]
    here = path("/api/v1", meta["namespace"], "pods", meta["name"])
    now = datetime.now(UTC)
    if "deletionTimestamp" in meta:
        asked = datetime.fromisoformat(meta["deletionTimestamp"]).timestamp() - meta["deletionGracePeriodSeconds"]
        if now.timestamp() - asked > 2:
            kube.delete(here, grace=0)
    elif not pod["spec"].get("nodeName"):
        kube.create(here + "/binding", {"apiVersion": "v1", "kind": "Binding", "metadata": {"name": meta["name"]},
                                        "target": {"apiVersion": "v1", "kind": "Node", "name": "here"}})
    elif pod["status"]["phase"] == "Pending" and now.timestamp() - datetime.fromisoformat(meta["creationTimestamp"]).timestamp() > 2:
        ready = "False" if "broken" in pod["spec"]["containers"][0]["image"] else "True"
        stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        kube.merge(here + "/status", {"status": {"phase": "Running", "conditions": [
            {"type": "Ready", "status": ready, "lastTransitionTime": stamp}]}})


def main() -> None:
    kube = Kube()
    while True:
        try:
            for pod in kube.list("/api/v1/pods")["items"]:
                try:
                    look_at(kube, pod)
                except ApiError as error:
                    print(error, file=sys.stderr)
        except Exception as error:          # the API server is away for a moment
            print(repr(error), file=sys.stderr)
        time.sleep(0.5)


if __name__ == "__main__":
    main()
