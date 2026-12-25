"""Brings one WebApp closer to what its spec asks for. Every call does one step, and the next call goes on."""

import time

from controller import rollout, scaling
from controller.kube import APPS, GROUP, ApiError, Kube, path
from controller.status import compute

LABEL_APP = f"{GROUP}/app"
LABEL_REVISION = f"{GROUP}/revision"


def new_pod(app: dict, revision: str) -> dict:
    meta, spec = app["metadata"], app["spec"]
    owner = {"apiVersion": app["apiVersion"], "kind": app["kind"], "name": meta["name"], "uid": meta["uid"],
             "controller": True, "blockOwnerDeletion": True}
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {
            "generateName": f"{meta['name']}-",
            "labels": {LABEL_APP: meta["name"], LABEL_REVISION: revision},
            "ownerReferences": [owner],
        },
        "spec": {"containers": [{"name": "web", "image": spec["image"], "env": spec["env"]}]},
    }


def reconcile(kube: Kube, app: dict) -> None:
    meta = app["metadata"]
    if "deletionTimestamp" in meta:
        return
    revision = rollout.revision(app)
    labelled = kube.list(path("/api/v1", meta["namespace"], "pods"), {LABEL_APP: meta["name"]})["items"]
    pods = scaling.pods_that_count(app, labelled)
    old = [pod for pod in pods if pod["metadata"]["labels"].get(LABEL_REVISION) != revision]
    new = [pod for pod in pods if pod not in old]
    if old:
        create, delete = rollout.plan(app, old, new)
    else:
        create = max(0, app["spec"]["replicas"] - len(new))
        delete = scaling.choose(new, max(0, len(new) - app["spec"]["replicas"]))

    for _ in range(create):
        kube.create(path("/api/v1", meta["namespace"], "pods"), new_pod(app, revision))
    for pod in delete:
        try:
            kube.delete(path("/api/v1", meta["namespace"], "pods", pod["metadata"]["name"]))
        except ApiError as error:
            if error.code != 404:
                raise

    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    status = compute(app, old, new, now)        # about the pods that were there before this step
    if status != app.get("status"):
        kube.replace(path(APPS, meta["namespace"], "webapps", meta["name"], "status"), {**app, "status": status})
