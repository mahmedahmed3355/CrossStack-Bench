`/app` has a Kubernetes operator for distributed training. A `TrainingJob` becomes a set of pods that train one PyTorch model
together with DistributedDataParallel. It worked in a demo, but not on our cluster, where machines disappear every day. Make the operator, its
manifests and the training worker behave as described in `docs/SPEC.md`.

What we have seen so far:

1. The API server accepts any nonsense as a `TrainingJob`, the operator has all rights on the cluster, and some of the status is lost.
2. The workers do not find each other. When that is fixed by hand, checkpoints are gone after a restart.
3. The status says `Running` or `Succeeded` when that is not true, and the operator writes it again all the time.
4. When a machine goes away, the job counts it as its own failure, or hangs. Sometimes workers of two rounds run at the same time.
5. A job that was scaled does not change, and a job that finds room for only some of its workers waits forever.
6. The operator itself dies when the API server restarts, and it does not notice what happens to the pods. Two operators work against each other.
7. The trained model depends on the number of workers and on interruptions. When one worker gets SIGTERM, the others hang or crash, and the last
   checkpoint is broken.

There is no GPU and no network, but there is a real Kubernetes API server for development:

    cluster/up.sh                                  # https://127.0.0.1:6443, kubectl is set up for it
    kubectl apply -f deploy/crd.yaml -f deploy/rbac.yaml
    python cluster/node.py --slots 3 &             # runs pods as local processes
    python -m controller.main &
    kubectl apply -f examples/job.yaml

You may change everything in `controller/`, `deploy/` and `trainer/` except `controller/kube.py` and `trainer/model.py`. Leave `cluster/`, `docs/` and
`data/` as they are. The checks use their own API server.
