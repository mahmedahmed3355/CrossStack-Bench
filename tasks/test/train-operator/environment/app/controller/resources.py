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
            }
        ],
    }


def service(job: dict) -> dict:
    """The address of the workers."""
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": owned_metadata(job, job["metadata"]["name"], {}),
        "spec": {
            "selector": {LABEL_JOB: job["metadata"]["name"]},
            "ports": [{"name": "rendezvous", "port": job["spec"]["port"]}],
        },
    }


def pod(job: dict, round_: int, rank: int, workers: int) -> dict:
    """Worker `rank` of a round with `workers` workers."""
    spec, meta = job["spec"], job["metadata"]
    env = {
        "RANK": rank,
        "WORLD_SIZE": spec["workers"],
        "MASTER_ADDR": meta["name"],
        "MASTER_PORT": spec["port"],
    }
    container = {
        "name": "worker",
        "image": spec["image"],
        "command": spec["command"],
        "env": [{"name": name, "value": str(value)} for name, value in env.items()] + spec.get("env", []),
    }
    pod_spec = {
        "containers": [container],
    }
    container["resources"] = {"limits": {"nvidia.com/gpu": str(spec["gpusPerWorker"])}}
    if "checkpointClaim" in spec:
        container["volumeMounts"] = [{"name": "checkpoints", "mountPath": CHECKPOINTS}]
        pod_spec["volumes"] = [{"name": "checkpoints", "emptyDir": {}}]  # TODO: use the claim
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": owned_metadata(
            job, pod_name(job, round_, rank), {LABEL_ROUND: str(round_), LABEL_RANK: str(rank)}
        ),
        "spec": pod_spec,
    }
