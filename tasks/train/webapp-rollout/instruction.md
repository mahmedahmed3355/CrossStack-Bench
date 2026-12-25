`/app` has a small Kubernetes controller. It keeps the pods of our web apps running and replaces them when there is a new version. It has three problems:

1. When a pod dies, no new one comes. When we scale an app down, healthy pods are deleted and broken ones stay. It also counts pods of other owners.
2. A new version replaces all pods at once, so the app is down for a while, and forever if the new version is broken. A change of `env` does nothing.
3. The status says that apps are ready when they are not, and it is written every second although nothing changes.

Fix `scaling.py`, `rollout.py` and `status.py` in `/app/controller`, as described in `docs/SPEC.md`. All other files are fine; do not change them.

There is a real Kubernetes API server to try it:

    cluster/up.sh                       # https://127.0.0.1:6443, kubectl is set up for it
    kubectl apply -f deploy/crd.yaml
    python cluster/kubelet.py &         # pretends to run the pods
    python -m controller.main &
    kubectl apply -f examples/app.yaml
