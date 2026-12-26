# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for train-operator, one unittest group per milestone.

Every group starts a Kubernetes API server of its own, as root and with new tokens. The operator and the workers
belong to the agent, so they only run as uid 1000; the operator gets a token with the rights from the spec.
This file never imports the code of the agent.

The groups do not depend on each other:

- api applies the manifests of the agent. All others use the reference manifests next to this file.
- gang, status, recovery and elastic run `controller.main --once` on a cluster in a known state: this file plays the
  kubelet, creates pods, and sets what their status says. Each group only looks at what its milestone is about.
- watch starts the real process, behind a proxy that can break the connection to the API server.
- worker starts the workers without Kubernetes, and compares with a training loop in this file.
"""

import json
import http.client
import http.server
import math
import os
import re
import secrets
import shutil
import signal
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path

import numpy as np
import torch

APP = Path("/app")
TESTS = Path(__file__).resolve().parent
REWARD_FILE = Path("/logs/verifier/reward.json")
AGENT_UID = 1000
SEED = os.environ.get("FORGE_SEED", "0")
GROUP = "ml.crossstack.dev"
JOBS = f"/apis/{GROUP}/v1"


def seeded(name):
    return np.random.default_rng(list(f"{name}-{SEED}".encode()))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# --- processes ---------------------------------------------------------------------------


def agent_pids():
    pids = []
    for entry in os.listdir("/proc"):
        if entry.isdecimal():
            try:
                status = Path(f"/proc/{entry}/status").read_text()
            except OSError:
                continue
            if str(AGENT_UID) in re.search(r"^Uid:(.*)", status, re.M)[1].split() \
                    and not re.search(r"^State:\s+[ZX]", status, re.M):
                pids.append(int(entry))
    return pids


def kill_agent_processes():
    deadline = time.monotonic() + 10
    while pids := agent_pids():
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if time.monotonic() > deadline:
            raise RuntimeError("could not stop the processes of uid 1000")
        time.sleep(0.05)


def wait_for(condition, timeout, message):
    deadline = time.monotonic() + timeout
    while not (value := condition()):
        if time.monotonic() > deadline:
            raise AssertionError(f"{message() if callable(message) else message} (waited {timeout} s)")
        time.sleep(0.03)
    return value


class Case(unittest.TestCase):
    maxDiff = 2000

    def setUp(self):
        kill_agent_processes()
        self.rng = seeded(self.id())
        self.folder = Path(tempfile.mkdtemp(prefix="check-"))
        self.folder.chmod(0o755)
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.addCleanup(kill_agent_processes)

    def new_folder(self, name):
        """A folder that the agent's code may write to."""
        path = self.folder / name
        path.mkdir()
        os.chown(path, AGENT_UID, AGENT_UID)
        return path

    def start(self, *command, env=None, piped=False):
        """Starts a command as uid 1000. Its output goes to the log, if wanted through a pipe."""
        with open(self.folder / "log", "ab") as out:
            if piped:
                out = subprocess.Popen(["cat"], stdin=subprocess.PIPE, stdout=out, start_new_session=True)
                self.addCleanup(out.wait)
                out = out.stdin
                self.addCleanup(out.close)
            return subprocess.Popen(
                list(map(str, command)), cwd=APP, user=AGENT_UID, group=AGENT_UID, extra_groups=[],
                start_new_session=True, stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8",
                     "PYTHONPATH": str(APP), "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
                     "PYTHONWARNINGS": "ignore", "OMP_NUM_THREADS": "1", **(env or {})})

    def log(self):
        return (self.folder / "log").read_text(errors="replace")[-2500:]

    def end(self, process, timeout, what):
        try:
            return process.wait(timeout)
        except subprocess.TimeoutExpired:
            self.fail(f"{what} is not done after {timeout} s\n{self.log()}")


# --- cluster -----------------------------------------------------------------------------


class ApiError(Exception):
    def __init__(self, code, message):
        super().__init__(f"{code}: {message}")
        self.code = code


class Cluster:
    """etcd and kube-apiserver in a folder that uid 1000 cannot read."""

    def __init__(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cluster-"))
        self.port, etcd, peer = free_port(), free_port(), free_port()
        self.admin, self.operator = secrets.token_hex(16), secrets.token_hex(16)
        (self.folder / "tokens.csv").write_text(
            f'{self.admin},admin,1,"system:masters"\n'
            f"{self.operator},system:serviceaccount:train-system:train-operator,2\n")
        key = self.folder / "sa.key"
        subprocess.run(["openssl", "genrsa", "-out", key, "2048"], check=True, stderr=subprocess.DEVNULL)
        self.context = ssl._create_unverified_context()
        self.processes = [
            self.start("etcd", "--data-dir", self.folder / "etcd", "--unsafe-no-fsync",
                       "--listen-client-urls", f"http://127.0.0.1:{etcd}", "--advertise-client-urls", f"http://127.0.0.1:{etcd}",
                       "--listen-peer-urls", f"http://127.0.0.1:{peer}"),
            self.start("kube-apiserver", "--etcd-servers", f"http://127.0.0.1:{etcd}", "--cert-dir", self.folder / "certs",
                       "--bind-address", "127.0.0.1", "--advertise-address", "127.0.0.1", "--secure-port", self.port,
                       "--token-auth-file", self.folder / "tokens.csv", "--authorization-mode", "RBAC",
                       "--service-account-key-file", key, "--service-account-signing-key-file", key,
                       "--service-account-issuer", "https://kubernetes.default.svc",
                       "--service-cluster-ip-range", "10.0.0.0/24", "--disable-admission-plugins", "ServiceAccount"),
        ]
        wait_for(lambda: self.answers("/readyz"), 90, lambda: "no API server\n" + self.log("kube-apiserver"))

    def start(self, name, *arguments):
        with open(self.folder / f"{name}.log", "wb") as log:
            return subprocess.Popen([f"/usr/local/bin/{name}", *map(str, arguments)], stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=log, start_new_session=True, cwd="/")

    def log(self, name):
        return (self.folder / f"{name}.log").read_text(errors="replace")[-1500:]

    def stop(self):
        for process in self.processes[::-1]:
            process.kill()
            process.wait()
        shutil.rmtree(self.folder, ignore_errors=True)

    def answers(self, path):
        try:
            self.call("GET", path)
        except (ApiError, OSError, http.client.HTTPException):
            return False
        return True

    def call(self, method, path, body=None, kind="application/json", accept="application/json"):
        for attempt in range(5):
            connection = http.client.HTTPSConnection("127.0.0.1", self.port, timeout=30, context=self.context)
            headers = {"Authorization": f"Bearer {self.admin}", "Accept": accept, "Content-Type": kind}
            connection.request(method, path, None if body is None else json.dumps(body), headers)
            response = connection.getresponse()
            text = response.read().decode()
            connection.close()
            if response.status == 429 and attempt < 4:
                time.sleep(1)
                continue
            if response.status >= 400:
                raise ApiError(response.status, text[:600])
            try:
                return json.loads(text)
            except ValueError:
                return text

    def apply(self, *files):
        command = ["/usr/local/bin/kubectl", "--server", f"https://127.0.0.1:{self.port}", "--insecure-skip-tls-verify",
                   "--token", self.admin, "--cache-dir", str(self.folder / "cache"), "apply"]
        for file in files:
            command += ["-f", str(file)]
        done = subprocess.run(command, capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "HOME": str(self.folder)})
        if done.returncode:
            raise AssertionError(f"kubectl apply failed:\n{done.stderr[-1500:]}")
        wait_for(lambda: self.answers(f"{JOBS}/trainingjobs"), 20, "TrainingJobs are not served")


def stamp(ago=0):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - ago))


def minimal(name, **spec):
    return {"apiVersion": f"{GROUP}/v1", "kind": "TrainingJob", "metadata": {"name": name},
            "spec": {"workers": 2, "image": "trainer:1", "command": ["train"], **spec}}


class ClusterCase(Case):
    manifests = (TESTS / "crd.yaml", TESTS / "rbac.yaml")

    @classmethod
    def setUpClass(cls):
        cls.cluster = Cluster()
        cls.addClassCleanup(cls.cluster.stop)
        cls.cluster.apply(*cls.manifests)
        cls.call = cls.cluster.call

    def setUp(self):
        super().setUp()
        for job in self.call("GET", f"{JOBS}/trainingjobs")["items"]:
            meta = job["metadata"]
            job_path = f"{JOBS}/namespaces/{meta['namespace']}/trainingjobs/{meta['name']}"
            if meta.get("finalizers"):
                self.call("PATCH", job_path, {"metadata": {"finalizers": None}}, "application/merge-patch+json")
            if "deletionTimestamp" not in meta:
                self.call("DELETE", job_path)
        for pod in self.call("GET", "/api/v1/pods")["items"]:
            self.remove(pod)
        self.namespace = self.new_namespace()

    def new_namespace(self):
        name = f"team-{secrets.token_hex(4)}"
        self.call("POST", "/api/v1/namespaces", {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": name}})
        return name

    # jobs

    def job_path(self, name, namespace=None):
        return f"{JOBS}/namespaces/{namespace or self.namespace}/trainingjobs/{name}"

    def new_job(self, name, namespace=None, **spec):
        return self.call("POST", f"{JOBS}/namespaces/{namespace or self.namespace}/trainingjobs", minimal(name, **spec))

    def get_job(self, name, namespace=None):
        return self.call("GET", self.job_path(name, namespace))

    def change_job(self, name, **spec):
        return self.call("PATCH", self.job_path(name), {"spec": spec}, "application/merge-patch+json")

    def job_in_round(self, name, round_=0, restarts=0, phase="Running", **spec):
        """A job whose status says that it is in this round, as an operator would have left it."""
        job = self.new_job(name, **spec)
        wanted = job["spec"]["workers"]
        job["status"] = {
            "observedGeneration": job["metadata"]["generation"], "phase": phase, "round": round_, "workers": wanted,
            "targetWorkers": wanted, "podsCreated": True, "restarts": restarts, "readyWorkers": 0,
            "conditions": [{"type": kind, "status": "True" if kind == phase else "False", "reason": phase, "message": "",
                            "lastTransitionTime": stamp(500)} for kind in ("Running", "Succeeded", "Failed")],
            "startTime": stamp(500),
        }
        return self.call("PUT", self.job_path(name) + "/status", job)

    # pods

    def pod_path(self, pod):
        return f"/api/v1/namespaces/{pod['metadata']['namespace']}/pods/{pod['metadata']['name']}"

    def new_pod(self, job, round_, rank, phase="Running", node=True, conditions=None, owner=True, name=None):
        meta = job["metadata"]
        labels = {f"{GROUP}/job": meta["name"], f"{GROUP}/round": str(round_), f"{GROUP}/rank": str(rank)}
        name = name or f"{meta['name']}-{round_}-{rank}"
        body = {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": name, "labels": labels},
                "spec": {"restartPolicy": "Never", "terminationGracePeriodSeconds": 300, "hostname": name, "subdomain": meta["name"],
                         "containers": [{"name": "worker", "image": "trainer:1", "command": ["train"]}]}}
        if owner:
            body["metadata"]["ownerReferences"] = [
                {"apiVersion": job["apiVersion"], "kind": job["kind"], "name": meta["name"], "controller": True,
                 "blockOwnerDeletion": True, "uid": meta["uid"] if owner is True else owner}]
        pod = self.call("POST", f"/api/v1/namespaces/{meta['namespace']}/pods", body)
        if node:
            self.bind(pod)
        if phase != "Pending" or conditions:
            pod = self.set_pod(pod, phase, conditions)
        return pod

    def bind(self, pod):
        self.call("POST", self.pod_path(pod) + "/binding", {
            "apiVersion": "v1", "kind": "Binding", "metadata": {"name": pod["metadata"]["name"]},
            "target": {"apiVersion": "v1", "kind": "Node", "name": "node-1"}})

    def set_pod(self, pod, phase, conditions=None):
        """As the kubelet does. `conditions` maps a type to a status, or to (status, reason, seconds ago)."""
        if conditions is None:
            conditions = {"Ready": "True" if phase == "Running" else "False"}
        listed = []
        for kind, value in conditions.items():
            status, reason, ago = value if isinstance(value, tuple) else (value, "", 0)
            listed.append({"type": kind, "status": status, "reason": reason, "lastTransitionTime": stamp(ago)})
        return self.call("PATCH", self.pod_path(pod) + "/status", {"status": {"phase": phase, "conditions": listed}},
                         "application/merge-patch+json")

    def remove(self, pod):
        """The machine of the pod says that it is gone."""
        try:
            self.call("DELETE", self.pod_path(pod), {"apiVersion": "v1", "kind": "DeleteOptions", "gracePeriodSeconds": 0})
        except ApiError as error:
            if error.code != 404:
                raise

    def remove_ending_pods(self):
        for pod in self.pods():
            if "deletionTimestamp" in pod["metadata"]:
                self.remove(pod)

    def pods(self, namespace=None):
        return self.call("GET", f"/api/v1/namespaces/{namespace or self.namespace}/pods")["items"]

    def names(self, ending=None):
        """Names of the pods; with `ending` only those that are being deleted, or only the others."""
        return sorted(pod["metadata"]["name"] for pod in self.pods()
                      if ending is None or ending == ("deletionTimestamp" in pod["metadata"]))

    def round_names(self, job, round_, workers):
        return sorted(f"{job}-{round_}-{rank}" for rank in range(workers))

    # the operator

    def operator_env(self, server=None):
        return {"KUBE_SERVER": server or f"https://127.0.0.1:{self.cluster.port}", "KUBE_TOKEN": self.cluster.operator}

    def once(self, times=1, server=None, code=0):
        for _ in range(times):
            process = self.start("python3", "-m", "controller.main", "--once", env=self.operator_env(server))
            found = self.end(process, 60, "controller.main --once")
            if code is not None:
                self.assertEqual(found, code, f"exit code of controller.main --once\n{self.log()}")

    def assert_round(self, name, round_, workers, restarts, **more):
        status = self.get_job(name).get("status", {})
        expected = {"round": round_, "workers": workers, "restarts": restarts, **more}
        self.assertEqual({key: status.get(key) for key in expected}, expected, f"status of {name}\n{self.log()}")


# --- api ---------------------------------------------------------------------------------


class ApiTests(ClusterCase):
    manifests = (APP / "deploy/crd.yaml", APP / "deploy/rbac.yaml")

    def refused(self, body, note):
        try:
            self.call("POST", f"{JOBS}/namespaces/{self.namespace}/trainingjobs", body)
        except ApiError as error:
            self.assertEqual(error.code, 422, f"{note}: {error}")
        else:
            self.fail(f"the API server accepts a job with {note}")

    def test_defaults(self):
        spec = self.new_job("small")["spec"]
        self.assertEqual(spec, {
            "workers": 2, "image": "trainer:1", "command": ["train"], "port": 29500, "gpusPerWorker": 0, "backoffLimit": 3,
            "scheduleTimeoutSeconds": 60, "gracePeriodSeconds": 30, "suspend": False})
        full = dict(workers=64, minWorkers=64, image="a", command=["a", "--b"], env=[{"name": "A", "value": ""}], port=1024,
                    gpusPerWorker=8, checkpointClaim="disk", backoffLimit=0, scheduleTimeoutSeconds=1, gracePeriodSeconds=0, suspend=True)
        self.assertEqual(self.new_job("a" * 39 + "9", **full)["spec"], full)

    def test_wrong_specs(self):
        wrong = [dict(workers=0), dict(workers=65), dict(workers="2"), dict(minWorkers=0), dict(minWorkers=3), dict(image=""),
                 dict(command=[]), dict(command="train"), dict(env=[{"name": "A"}]), dict(env=[{"name": "", "value": "1"}]),
                 dict(port=1023), dict(port=65536), dict(gpusPerWorker=-1), dict(checkpointClaim=""), dict(backoffLimit=-1),
                 dict(scheduleTimeoutSeconds=0), dict(gracePeriodSeconds=-1), dict(suspend="no")]
        for spec in wrong:
            self.refused(minimal("wrong", **spec), f"{spec}")
        for missing in ("workers", "image", "command"):
            body = minimal("wrong")
            del body["spec"][missing]
            self.refused(body, f"no {missing}")
        body = minimal("wrong")
        del body["spec"]
        self.refused(body, "no spec")

    def test_names(self):
        for name in ("a" * 41, "1st", "a.b", "0"):
            self.refused(minimal(name), f"the name {name!r}")
        for name in ("a", "a-1", "x" * 40):
            self.new_job(name)

    def test_change_to_a_wrong_spec(self):
        self.new_job("job", workers=4, minWorkers=3)
        with self.assertRaises(ApiError):
            self.change_job("job", workers=2)

    def test_status(self):
        job = self.new_job("job")
        status = {"observedGeneration": 1, "phase": "Running", "round": 0, "workers": 2, "targetWorkers": 3, "podsCreated": True,
                  "restarts": 1, "readyWorkers": 2, "startTime": stamp(9), "completionTime": stamp(),
                  "conditions": [{"type": "Running", "status": "True", "reason": "Running", "message": "",
                                  "lastTransitionTime": stamp()}]}
        for phase in ("Pending", "Restarting", "Suspended", "Succeeded", "Failed", "Running"):
            job["status"] = {**status, "phase": phase}
            job["spec"]["workers"] = 7
            job = self.call("PUT", self.job_path("job") + "/status", job)
            self.assertEqual(job["status"], {**status, "phase": phase}, "some fields of the status are lost")
            self.assertEqual(job["spec"]["workers"], 2, "a write of the status changes the spec")
        self.assertEqual(job["metadata"]["generation"], 1)
        job["status"]["phase"] = "Failed"
        job["spec"]["workers"] = 3
        job = self.call("PUT", self.job_path("job"), job)
        self.assertEqual((job["status"]["phase"], job["metadata"]["generation"]), ("Running", 2), "status is no subresource")

    def test_kubectl(self):
        found = self.call("GET", f"{JOBS}")["resources"]
        self.assertIn("tj", next(r for r in found if r["name"] == "trainingjobs").get("shortNames", []))
        job = self.new_job("job", workers=5)
        job["status"] = {"phase": "Running", "round": 0, "workers": 3, "targetWorkers": 5, "podsCreated": True, "restarts": 7,
                         "readyWorkers": 1, "conditions": [], "observedGeneration": 1}
        self.call("PUT", self.job_path("job") + "/status", job)
        table = self.call("GET", f"{JOBS}/namespaces/{self.namespace}/trainingjobs",
                          accept="application/json;as=Table;v=v1;g=meta.k8s.io")
        row = dict(zip([c["name"] for c in table["columnDefinitions"]], table["rows"][0]["cells"]))
        self.assertEqual({name: row.get(name) for name in ("Phase", "Workers", "Ready", "Restarts")},
                         {"Phase": "Running", "Workers": 5, "Ready": 1, "Restarts": 7})
        self.assertRegex(str(row.get("Age")), r"^\d+s$")
        scale = self.call("GET", self.job_path("job") + "/scale")
        self.assertEqual((scale["spec"]["replicas"], scale["status"]["replicas"]), (5, 3))
        scale["spec"]["replicas"] = 4
        self.call("PUT", self.job_path("job") + "/scale", scale)
        self.assertEqual(self.get_job("job")["spec"]["workers"], 4)

    def test_rights(self):
        def may(verb, resource, namespace="", user="system:serviceaccount:train-system:train-operator"):
            resource, _, group = resource.partition(".")
            resource, _, part = resource.partition("/")
            asked = {"verb": verb, "resource": resource, "group": group, "subresource": part}
            if namespace:
                asked["namespace"] = namespace
            answer = self.call("POST", "/apis/authorization.k8s.io/v1/subjectaccessreviews", {
                "apiVersion": "authorization.k8s.io/v1", "kind": "SubjectAccessReview",
                "spec": {"user": user, "groups": ["system:serviceaccounts", "system:authenticated"], "resourceAttributes": asked}})
            return answer["status"]["allowed"]

        jobs, leases = f"trainingjobs.{GROUP}", "leases.coordination.k8s.io"
        needed = {
            "": [("get list watch", jobs), ("get update patch", f"trainingjobs/status.{GROUP}"), ("update", f"trainingjobs/finalizers.{GROUP}"),
                 ("get list watch create delete", "pods"), ("get create", "services")],
            "train-system": [("get create update", leases)],
        }
        verbs = "get list watch create update patch delete deletecollection".split()
        allowed = {(namespace, verb, resource) for namespace, rules in needed.items() for some, resource in rules for verb in some.split()}
        self.call("GET", "/api/v1/namespaces/train-system/serviceaccounts/train-operator")
        for resource in (jobs, f"trainingjobs/status.{GROUP}", f"trainingjobs/finalizers.{GROUP}", "pods", "services", leases, "secrets",
                         "pods/exec", "nodes", "configmaps", "deployments.apps", "clusterroles.rbac.authorization.k8s.io", "serviceaccounts/token"):
            for verb in verbs:
                expected = ("", verb, resource) in allowed
                self.assertEqual(may(verb, resource), expected, f"may the operator {verb} {resource} in all namespaces?")
                here = expected or ("train-system", verb, resource) in allowed
                self.assertEqual(may(verb, resource, "train-system"), here, f"may the operator {verb} {resource} in train-system?")
        self.assertFalse(may("create", "pods", "default", user="system:serviceaccount:default:default"), "others got rights too")


# --- gang --------------------------------------------------------------------------------


class GangTests(ClusterCase):
    def env_of(self, pod):
        return {item["name"]: item.get("value") for item in pod["spec"]["containers"][0]["env"]}      # the last one counts

    def assert_owned(self, item, job):
        owners = item["metadata"].get("ownerReferences", [])
        self.assertEqual(owners, [{"apiVersion": f"{GROUP}/v1", "kind": "TrainingJob", "name": job["metadata"]["name"],
                                   "uid": job["metadata"]["uid"], "controller": True, "blockOwnerDeletion": True}])

    def assert_gang(self, job, round_, workers):
        meta, spec = job["metadata"], job["spec"]
        name, namespace = meta["name"], meta["namespace"]
        service = self.call("GET", f"/api/v1/namespaces/{namespace}/services/{name}")
        self.assert_owned(service, job)
        self.assertEqual(service["spec"].get("clusterIP"), "None", "the Service is not headless")
        self.assertTrue(service["spec"].get("publishNotReadyAddresses"), "workers are only found when they are ready")
        self.assertEqual([port["port"] for port in service["spec"]["ports"]], [spec["port"]])
        pods = {pod["metadata"]["name"]: pod for pod in self.pods(namespace) if pod["metadata"]["labels"][f"{GROUP}/job"] == name}
        self.assertEqual(sorted(pods), self.round_names(name, round_, workers))
        for rank in range(workers):
            pod = pods[f"{name}-{round_}-{rank}"]
            labels = pod["metadata"]["labels"]
            self.assert_owned(pod, job)
            self.assertLessEqual(service["spec"]["selector"].items(), labels.items(), "the Service does not select the pod")
            self.assertEqual({key: labels.get(f"{GROUP}/{key}") for key in ("job", "round", "rank")},
                             {"job": name, "round": str(round_), "rank": str(rank)})
            found = pod["spec"]
            self.assertEqual((found["restartPolicy"], found.get("hostname"), found.get("subdomain")),
                             ("Never", f"{name}-{round_}-{rank}", name), "restartPolicy, hostname, subdomain")
            self.assertEqual(found["terminationGracePeriodSeconds"], spec["gracePeriodSeconds"])
            self.assertEqual(len(found["containers"]), 1)
            container = found["containers"][0]
            self.assertEqual((container["name"], container["image"], container["command"]), ("worker", spec["image"], spec["command"]))
            env = self.env_of(pod)
            wanted = {item["name"]: item["value"] for item in spec.get("env", [])}
            wanted |= {"RANK": str(rank), "WORLD_SIZE": str(workers), "MASTER_PORT": str(spec["port"]),
                       "MASTER_ADDR": f"{name}-{round_}-0.{name}.{namespace}.svc"}
            self.assertEqual({key: env.get(key) or "" for key in wanted}, wanted)
            limits = container.get("resources", {}).get("limits", {})
            gpus = spec["gpusPerWorker"]
            self.assertEqual(limits.get("nvidia.com/gpu"), str(gpus) if gpus else None, "limit for nvidia.com/gpu")
            claims = {v["name"]: v["persistentVolumeClaim"]["claimName"] for v in found.get("volumes", []) if "persistentVolumeClaim" in v}
            mounts = {claims.get(m["name"]): m["mountPath"] for m in container.get("volumeMounts", [])}
            claim = spec.get("checkpointClaim")
            self.assertEqual(mounts, {claim: "/checkpoints"} if claim else {}, "mounted claims")

    def test_all_fields(self):
        workers = int(self.rng.integers(2, 6))
        env = [{"name": "TEAM", "value": "vision"}, {"name": "RANK", "value": "77"}, {"name": "EMPTY", "value": ""},
               {"name": "MASTER_ADDR", "value": "elsewhere"}]
        job = self.new_job("big", workers=workers, image="registry/train:7", command=["python", "-m", "x", "--flag"], env=env,
                           port=int(self.rng.integers(2000, 60000)), gpusPerWorker=2, checkpointClaim="disk-1", gracePeriodSeconds=77)
        self.once()
        self.assert_gang(job, 0, workers)

    def test_same_name_in_two_namespaces(self):
        other = self.new_namespace()
        jobs = [self.new_job("twin", workers=1), self.new_job("twin", namespace=other, workers=3), self.new_job("twin-0", workers=2)]
        self.once()
        for job in jobs:
            self.assert_gang(job, 0, job["spec"]["workers"])
        before = {pod["metadata"]["uid"] for pod in self.pods() + self.pods(other)}
        self.once(2)
        self.assertEqual({pod["metadata"]["uid"] for pod in self.pods() + self.pods(other)}, before, "pods were made again")

    def test_smaller_round(self):
        """A later round that has fewer workers than the job wants."""
        job = self.small_round()
        self.once()
        self.assert_gang(job, 3, 2)

    def small_round(self):
        job = self.new_job("less", workers=4, minWorkers=1, checkpointClaim="c")
        job["status"] = {"observedGeneration": 1, "phase": "Restarting", "round": 3, "workers": 2, "targetWorkers": 4,
                         "podsCreated": False, "restarts": 1, "readyWorkers": 0, "conditions": [], "startTime": stamp(60)}
        return self.call("PUT", self.job_path("less") + "/status", job)


# --- status ------------------------------------------------------------------------------


class StatusTests(ClusterCase):
    def assert_status(self, name, **expected):
        status = self.get_job(name).get("status", {})
        self.assertEqual({key: status.get(key) for key in expected}, expected, f"status of {name}\n{self.log()}")
        self.assert_conditions(status)
        return status

    def assert_conditions(self, status):
        phase = status["phase"]
        found = {c["type"]: (c["status"], c.get("reason")) for c in status["conditions"]}
        self.assertEqual(found, {kind: ("True" if kind == phase else "False", phase) for kind in ("Running", "Succeeded", "Failed")})
        self.assertEqual(len(status["conditions"]), 3)

    def seen(self, version):
        """All versions of the jobs since a resourceVersion."""
        text = self.call("GET", f"{JOBS}/namespaces/{self.namespace}/trainingjobs?watch=1&resourceVersion={version}&timeoutSeconds=1")
        lines = [text] if isinstance(text, dict) else map(json.loads, text.splitlines())
        return [event["object"] for event in lines if event["type"] == "MODIFIED"]

    def test_first_status(self):
        self.new_job("job", workers=2)
        self.once()
        status = self.assert_status("job", phase="Pending", round=0, workers=2, targetWorkers=2, podsCreated=True, restarts=0,
                                    readyWorkers=0, observedGeneration=1)
        self.assertNotIn("startTime", status)
        self.assertNotIn("completionTime", status)

    def test_running_means_all(self):
        job = self.job_in_round("job", workers=3, phase="Pending")
        pods = [self.new_pod(job, 0, 0), self.new_pod(job, 0, 1, "Pending"), self.new_pod(job, 0, 2, conditions={"Ready": "False"})]
        self.once()
        self.assert_status("job", phase="Pending", readyWorkers=1)
        self.set_pod(pods[1], "Running")
        self.once()
        self.assert_status("job", phase="Running", readyWorkers=2)
        self.set_pod(pods[0], "Succeeded")
        self.set_pod(pods[2], "Running")
        self.once()
        self.assert_status("job", phase="Running", readyWorkers=2)
        self.set_pod(pods[1], "Succeeded")
        self.set_pod(pods[2], "Succeeded")
        self.once()
        self.assertIn("completionTime", self.assert_status("job", phase="Succeeded", readyWorkers=0))

    def test_times(self):
        self.new_job("job", workers=1)
        self.once()
        pod = self.pods()[0]
        self.bind(pod)
        self.set_pod(pod, "Running")
        before = stamp(1)
        self.once()
        started = self.assert_status("job", phase="Running")
        self.assertGreaterEqual(started["startTime"], before)
        self.assertLessEqual(started["startTime"], stamp())
        first = {c["type"]: c["lastTransitionTime"] for c in started["conditions"]}
        self.assertGreaterEqual(first["Running"], before)
        time.sleep(2.1)
        self.set_pod(pod, "Running", {"Ready": "False"})            # the status changes, but no condition of the job does
        self.once()
        status = self.assert_status("job", phase="Running", readyWorkers=0, startTime=started["startTime"])
        self.assertEqual({c["type"]: c["lastTransitionTime"] for c in status["conditions"]}, first, "lastTransitionTime moved")
        self.set_pod(pod, "Succeeded")
        self.once()
        ended = self.assert_status("job", phase="Succeeded", startTime=started["startTime"])
        moved = {c["type"]: c["lastTransitionTime"] for c in ended["conditions"]}
        self.assertEqual(moved["Failed"], first["Failed"])
        self.assertGreater(moved["Running"], first["Running"])
        self.assertGreater(moved["Succeeded"], first["Succeeded"])
        self.assertGreater(ended["completionTime"], started["startTime"])

    def test_nothing_changed_nothing_written(self):
        steady = self.job_in_round("steady", workers=2)
        for rank in range(2):
            self.new_pod(steady, 0, rank)
        self.new_job("fresh")
        self.once()
        before = {name: self.get_job(name)["metadata"]["resourceVersion"] for name in ("steady", "fresh")}
        self.assert_status("steady", startTime=steady["status"]["startTime"])
        time.sleep(1.1)
        self.once(2)
        after = {name: self.get_job(name)["metadata"]["resourceVersion"] for name in before}
        self.assertEqual(after, before, "the status was written although nothing had changed")

    def test_observed_generation(self):
        job = self.job_in_round("job", workers=3, minWorkers=2)
        for rank in range(3):
            self.new_pod(job, 0, rank)
        self.once()
        self.assert_status("job", observedGeneration=1)
        self.change_job("job", minWorkers=1)
        self.once()
        self.assert_status("job", observedGeneration=2, phase="Running", round=0)

    def test_failed_and_restarting(self):
        final = self.job_in_round("final", workers=2, backoffLimit=0)
        again = self.job_in_round("again", workers=2, backoffLimit=5)
        for job in (final, again):
            self.new_pod(job, 0, 0, "Failed")
            self.new_pod(job, 0, 1, "Succeeded")
        version = self.call("GET", f"{JOBS}/trainingjobs")["metadata"]["resourceVersion"]
        self.once()
        self.assertIn("completionTime", self.assert_status("final", phase="Failed", startTime=final["status"]["startTime"]))
        seen = [job["status"] for job in self.seen(version) if job["metadata"]["name"] == "again"]
        self.assertTrue(seen, "no status was written")
        between = [status for status in seen if not status["podsCreated"]]
        self.assertTrue(between, "the new round was not in the status before its pods")
        for status in between:
            self.assertEqual((status["phase"], status["round"], status["readyWorkers"]), ("Restarting", 1, 0))
            self.assertEqual(status["startTime"], again["status"]["startTime"])
            self.assert_conditions(status)

    def test_suspended(self):
        self.new_job("job", suspend=True)
        self.once()
        self.assert_status("job", phase="Suspended", round=0)


# --- recovery ----------------------------------------------------------------------------


class RecoveryTests(ClusterCase):
    def gang(self, name, phases, **options):
        """A job whose current round has pods in these phases."""
        job = self.job_in_round(name, workers=len(phases), **options)
        return job, [self.new_pod(job, options.get("round_", 0), rank, phase) for rank, phase in enumerate(phases)]

    def test_failure_replaces_the_whole_round(self):
        _, pods = self.gang("job", ["Running", "Running", "Running"], round_=4, restarts=1)
        self.set_pod(pods[int(self.rng.integers(3))], "Failed")
        self.once()
        self.assert_round("job", 5, 3, 2, podsCreated=False)
        self.assertEqual(len(self.names(ending=True)), 2, "the other workers are not being stopped")
        self.once(2)
        self.assertEqual(self.names(ending=False), [], "new workers were started while old ones are still there")
        self.remove(next(pod for pod in self.pods()))
        self.once()
        self.assertEqual(self.names(ending=False), [], "new workers were started while an old one is still there")
        self.remove_ending_pods()
        self.once()
        self.assertEqual(self.names(), self.round_names("job", 5, 3))
        self.assert_round("job", 5, 3, 2, podsCreated=True)
        self.once(2)
        self.assert_round("job", 5, 3, 2)
        self.assertEqual(self.names(), self.round_names("job", 5, 3))

    def test_backoff_limit(self):
        _, pods = self.gang("job", ["Running", "Running"], backoffLimit=2)
        for count in range(2):
            self.set_pod(pods[0], "Failed")
            self.once()
            self.remove_ending_pods()
            self.once()
            self.assert_round("job", count + 1, 2, count + 1)
            pods = self.pods()
            for pod in pods:
                self.bind(pod)
                self.set_pod(pod, "Running")
        self.set_pod(pods[1], "Failed")
        self.once()
        self.assert_round("job", 2, 2, 2, phase="Failed")
        self.once()
        self.assertEqual(self.names(ending=True), [pods[0]["metadata"]["name"]], "running pods must be stopped, ended ones stay")
        self.remove_ending_pods()
        self.change_job("job", workers=3, backoffLimit=9)
        self.once(2)
        self.assert_round("job", 2, 2, 2, phase="Failed")
        self.assertEqual(self.names(), [pods[1]["metadata"]["name"]])

    def test_disruptions_do_not_count(self):
        def missing(pods):
            self.remove(pods[1])

        def missing_and_crashed(pods):
            self.remove(pods[2])
            self.set_pod(pods[0], "Failed")

        def ending(pods):
            self.call("DELETE", self.pod_path(pods[1]))
            self.set_pod(pods[0], "Failed")

        def evicted(pods):
            self.set_pod(pods[2], "Failed", {"DisruptionTarget": ("True", "EvictionByEvictionAPI", 1)})
            self.set_pod(pods[0], "Failed")
            self.set_pod(pods[1], "Failed")

        def announced(pods):
            self.set_pod(pods[0], "Running", {"Ready": "True", "DisruptionTarget": ("True", "PreemptionByScheduler", 1)})

        events = [missing, missing_and_crashed, ending, evicted, announced]
        for event in events:
            _, pods = self.gang(event.__name__.replace("_", "-"), ["Running"] * 3, backoffLimit=0, round_=7)
            event(pods)
        self.once(2)
        self.remove_ending_pods()
        self.once()
        for event in events:
            name = event.__name__.replace("_", "-")
            self.assert_round(name, 8, 3, 0, podsCreated=True)
            self.assertEqual([n for n in self.names() if n.startswith(name + "-8-")], self.round_names(name, 8, 3))
            self.assertEqual([n for n in self.names() if n.startswith(name + "-7-")], [])

    def test_no_disruption(self):
        _, pods = self.gang("job", ["Running", "Running"])
        self.set_pod(pods[0], "Failed", {"DisruptionTarget": ("False", "", 1)})
        self.once()
        self.assert_round("job", 1, 2, 1)

    def test_healthy_rounds_are_left_alone(self):
        self.gang("a", ["Running", "Succeeded", "Pending"])
        self.gang("b", ["Pending", "Pending"], round_=2, restarts=2)
        self.gang("c", ["Succeeded", "Running"], backoffLimit=0)
        before = self.names(ending=False)
        self.once(2)
        self.assertEqual(self.names(ending=False), before)
        self.assert_round("a", 0, 3, 0)
        self.assert_round("b", 2, 2, 2)
        self.assert_round("c", 0, 2, 0)

    def test_new_round_has_the_wanted_size(self):
        job = self.small_job()
        pods = [self.new_pod(job, 1, rank) for rank in range(2)]
        self.remove(pods[1])
        self.once()
        self.remove_ending_pods()
        self.once()
        self.assert_round("small", 2, 4, 0, targetWorkers=4)
        self.assertEqual(self.names(), self.round_names("small", 2, 4))

    def small_job(self):
        job = self.new_job("small", workers=4, minWorkers=1)
        job["status"] = {"observedGeneration": 1, "phase": "Running", "round": 1, "workers": 2, "targetWorkers": 4, "podsCreated": True,
                         "restarts": 0, "readyWorkers": 2, "conditions": [], "startTime": stamp(60)}
        return self.call("PUT", self.job_path("small") + "/status", job)

    def test_operator_dies_in_the_middle(self):
        """Requests of the operator fail one after the other, as if it had died there. Nothing may count twice."""
        self.gang("job", ["Failed", "Running", "Running"], backoffLimit=1)
        proxy = Proxy(self.cluster)
        self.addCleanup(proxy.stop)
        proxy.rule = lambda method, path, body: 500 if method == "DELETE" else None
        self.once(server=proxy.url, code=None)
        self.assert_round("job", 1, 3, 1, podsCreated=False)
        proxy.rule = None
        self.once(server=proxy.url)
        self.remove_ending_pods()
        creates = []

        def second_create_fails(method, path, body):
            if method == "POST" and path.endswith("/pods"):
                creates.append(path)
                return 500 if len(creates) > 1 else None

        proxy.rule = second_create_fails
        self.once(server=proxy.url, code=None)
        self.assertEqual(len(self.names()), 1)
        self.assert_round("job", 1, 3, 1, podsCreated=False)
        proxy.rule = None
        self.once(server=proxy.url)
        self.assertEqual(self.names(), self.round_names("job", 1, 3))
        self.assert_round("job", 1, 3, 1, podsCreated=True)

    def test_suspend(self):
        self.gang("job", ["Running", "Failed"], backoffLimit=0)
        self.new_job("never", suspend=True)
        self.change_job("job", suspend=True)
        self.once(2)
        self.assertEqual(self.names(ending=False), [])
        self.remove_ending_pods()
        self.once(2)
        self.assertEqual(self.names(), [])
        self.assert_round("job", 1, 2, 0)
        self.assert_round("never", 0, 2, 0)
        self.change_job("job", suspend=False)
        self.change_job("never", suspend=False)
        self.once()
        self.assertEqual(self.names(), sorted(self.round_names("job", 1, 2) + self.round_names("never", 0, 2)))

    def test_pods_of_others(self):
        job, pods = self.gang("job", ["Running", "Running"])
        self.new_pod(job, 0, 1, "Failed", owner=False, name="copied-labels")
        self.new_pod(job, 3, 0, "Running", owner="11111111-2222-3333-4444-555555555555", name="older-job")
        everyone = self.names()
        self.once(2)
        self.assertEqual(self.names(ending=False), everyone)
        self.assert_round("job", 0, 2, 0)
        self.set_pod(pods[0], "Failed")
        self.once()
        self.remove_ending_pods()
        self.once()
        self.assertEqual(self.names(ending=False), sorted(["copied-labels", "older-job", *self.round_names("job", 1, 2)]))

    def test_deleted_job(self):
        _, pods = self.gang("job", ["Running", "Failed"])
        self.call("PATCH", self.job_path("job"), {"metadata": {"finalizers": ["example.com/wait"]}}, "application/merge-patch+json")
        self.call("DELETE", self.job_path("job"))
        self.remove(pods[0])
        self.once(2)
        self.assertEqual(self.names(ending=False), ["job-0-1"], "a job that is being deleted must be left alone")
        self.assert_round("job", 0, 2, 0)

    def test_success(self):
        self.gang("job", ["Succeeded", "Succeeded"])
        self.once(2)
        self.assert_round("job", 0, 2, 0, phase="Succeeded")
        self.assertEqual(self.names(), self.round_names("job", 0, 2))
        self.change_job("job", workers=3)
        self.remove(self.pods()[0])
        self.once(2)
        self.assert_round("job", 0, 2, 0, phase="Succeeded")
        self.assertEqual(len(self.names()), 1)


# --- elastic -----------------------------------------------------------------------------

NO_ROOM = "Unschedulable"


class ElasticTests(ClusterCase):
    def gang(self, name, waits, workers=None, minWorkers=None, timeout=60, reason=NO_ROOM, target=None):
        """A job whose pods have a node (None), or have been waiting for one for some seconds."""
        spec = {"workers": workers or len(waits), "scheduleTimeoutSeconds": timeout}
        if minWorkers:
            spec["minWorkers"] = minWorkers
        job = self.new_job(name, **spec)
        job["status"] = {"observedGeneration": 1, "phase": "Pending", "round": 2, "workers": len(waits),
                         "targetWorkers": target or spec["workers"], "podsCreated": True, "restarts": 1, "readyWorkers": 0, "conditions": []}
        job = self.call("PUT", self.job_path(name) + "/status", job)
        for rank, seconds in enumerate(waits):
            if seconds is None:
                self.new_pod(job, 2, rank, "Running")
            else:
                self.new_pod(job, 2, rank, "Pending", node=False, conditions={"PodScheduled": ("False", reason, seconds)})
        return job

    def settle(self):
        """Lets the operator finish: old pods are gone as soon as they are deleted."""
        for _ in range(2):
            self.once()
            self.remove_ending_pods()
        self.once()

    def assert_new_round(self, name, workers, target):
        self.assert_round(name, 3, workers, 1, targetWorkers=target, podsCreated=True)
        self.assertEqual([n for n in self.names() if n.startswith(name + "-")], self.round_names(name, 3, workers))

    def assert_same_round(self, name, workers):
        self.assert_round(name, 2, workers, 1, podsCreated=True)
        self.assertEqual([n for n in self.names(ending=False) if n.startswith(name + "-")], self.round_names(name, 2, workers))

    def test_scaling(self):
        self.gang("up", [None, None])
        self.gang("down", [None, None, None])
        self.gang("same", [None, None, None])
        self.change_job("up", workers=5)
        self.change_job("down", workers=1)
        self.change_job("same", minWorkers=2, backoffLimit=8)
        self.settle()
        self.assert_new_round("up", 5, 5)
        self.assert_new_round("down", 1, 1)
        self.assert_same_round("same", 3)

    def test_room_for_some(self):
        self.gang("fits", [None, 90, None, 70, None], minWorkers=2)
        self.gang("just-fits", [None, 61, None], minWorkers=2)
        self.gang("too-few", [None, 90, 90, 90], minWorkers=2)
        self.gang("all-or-nothing", [None, None, 90])
        self.settle()
        self.assert_new_round("fits", 3, 5)
        self.assert_new_round("just-fits", 2, 3)
        self.assert_same_round("too-few", 4)
        self.assert_same_round("all-or-nothing", 3)

    def test_not_yet(self):
        self.gang("soon", [None, 40, 20], minWorkers=1)
        self.gang("later", [None, None, 500], minWorkers=1, timeout=3600)
        self.gang("gated", [None, None, 500], minWorkers=1, reason="SchedulingGated")
        self.gang("quick", [None, None, 5], minWorkers=1, timeout=3)
        self.settle()
        self.assert_same_round("soon", 3)
        self.assert_same_round("later", 3)
        self.assert_same_round("gated", 3)
        self.assert_new_round("quick", 2, 3)

    def test_small_round_is_left_alone(self):
        self.gang("small", [None, None], workers=4, minWorkers=1, target=4)
        self.gang("smaller", [None, None, 90], workers=6, minWorkers=1, target=6)
        self.gang("grown", [None, None], workers=4, minWorkers=1, target=3)
        self.settle()
        self.assert_same_round("small", 2)
        self.assert_new_round("smaller", 2, 6)
        self.assert_new_round("grown", 4, 4)

    def test_shrinks_twice(self):
        self.gang("job", [None, None, None, 90], minWorkers=1)
        self.settle()
        self.assert_new_round("job", 3, 4)
        pods = self.pods()
        for number, pod in enumerate(pods):
            if number < 2:
                self.bind(pod)
            else:
                self.set_pod(pod, "Pending", {"PodScheduled": ("False", NO_ROOM, 100)})
        self.settle()
        self.assert_round("job", 4, 2, 1, targetWorkers=4)


# --- watch -------------------------------------------------------------------------------


class Proxy:
    """An HTTP proxy in front of the API server.

    `rule(method, path, body)` can return None to pass a request on, an HTTP code to answer with an error,
    "drop" to break the connection, "silent" for a watch without events, or "gone" for a watch that is too old.
    """

    def __init__(self, cluster):
        proxy = self
        self.rule, self.requests, self.connections, self.down = None, [], set(), False

        class Handler(http.server.BaseHTTPRequestHandler):
            def handle_any(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode()
                proxy.requests.append((time.monotonic(), self.command, self.path))
                action = proxy.rule(self.command, self.path, body) if proxy.rule else None
                if proxy.down or action == "drop":
                    self.connection.shutdown(socket.SHUT_RDWR)
                elif isinstance(action, int):
                    self.answer(action, {"kind": "Status", "status": "Failure", "code": action, "message": "from the test",
                                         "reason": {409: "Conflict", 500: "InternalError"}.get(action, "")})
                elif action == "gone":
                    self.answer(200, {"type": "ERROR", "object": {"kind": "Status", "status": "Failure", "code": 410,
                                                                  "reason": "Expired", "message": "too old resource version"}})
                elif action == "silent":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.flush()
                    self.hold()
                else:
                    self.forward(body)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = handle_any

            def hold(self):
                proxy.connections.add(self.connection)
                try:
                    while self.connection.recv(1):
                        pass
                except OSError:
                    pass
                finally:
                    proxy.connections.discard(self.connection)

            def answer(self, code, body):
                data = (json.dumps(body) + "\n").encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def forward(self, body):
                upstream = http.client.HTTPSConnection("127.0.0.1", cluster.port, timeout=120, context=cluster.context)
                headers = {k: v for k, v in self.headers.items() if k.lower() in ("authorization", "accept", "content-type")}
                proxy.connections.add(self.connection)
                try:
                    upstream.request(self.command, self.path, body or None, headers)
                    response = upstream.getresponse()
                    self.send_response(response.status)
                    self.send_header("Content-Type", response.getheader("Content-Type", "application/json"))
                    self.end_headers()
                    while data := response.read1(65536):
                        self.wfile.write(data)
                        self.wfile.flush()
                except (OSError, http.client.HTTPException):
                    pass
                finally:
                    proxy.connections.discard(self.connection)
                    upstream.close()

            def log_message(self, *_):
                pass

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, *_):
                pass

        self.server = Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def break_connections(self):
        for connection in list(self.connections):
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def stop(self):
        self.break_connections()
        self.server.shutdown()
        self.server.server_close()


LEASE = "/apis/coordination.k8s.io/v1/namespaces/train-system/leases/train-operator"


def is_watch(path):
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)
    return query.get("watch", [""])[0] in ("1", "true", "True")


class WatchTests(ClusterCase):
    def setUp(self):
        super().setUp()
        try:
            self.call("DELETE", LEASE)
        except ApiError:
            pass

    def operator(self, *options, wait=True, lease=15, resync=3600):
        """Starts an operator with a proxy of its own."""
        proxy = Proxy(self.cluster)
        self.addCleanup(proxy.stop)
        proxy.process = self.start("python3", "-m", "controller.main", "--lease-namespace", "train-system", "--lease-seconds", lease,
                                   "--resync-seconds", resync, *options, env=self.operator_env(proxy.url))
        if wait:
            wait_for(lambda: self.holder() and any(is_watch(path) for _, _, path in proxy.requests), 15,
                     lambda: f"the operator holds no lease or watches nothing\n{self.log()}")
        return proxy

    def holder(self):
        try:
            return self.call("GET", LEASE)["spec"].get("holderIdentity") or ""
        except ApiError:
            return ""

    def wait_for_pods(self, job, workers, timeout=3.5, round_=0):
        wait_for(lambda: self.round_names(job, round_, workers) == [n for n in self.names(ending=False) if n.startswith(f"{job}-{round_}-")],
                 timeout, lambda: f"round {round_} of {job} has no pods; there are {self.names()}\n{self.log()}")

    def assert_works(self, name, timeout=3.5):
        self.new_job(name)
        self.wait_for_pods(name, 2, timeout)

    def test_reacts_to_jobs_and_pods(self):
        self.new_job("early")
        proxy = self.operator()
        self.wait_for_pods("early", 2)
        self.assert_works("late")
        pods = [pod for pod in self.pods() if pod["metadata"]["name"].startswith("late")]
        for pod in pods:
            self.bind(pod)
            self.set_pod(pod, "Running")
        time.sleep(1)
        for pod in pods:
            self.set_pod(pod, "Failed")
        self.wait_for_pods("late", 2, round_=1)
        time.sleep(1.5)
        begin = time.monotonic()
        time.sleep(5)
        busy = [entry for entry in proxy.requests if entry[0] > begin]
        self.assertLess(len(busy), 10, f"requests in 5 quiet seconds: {[e[1:] for e in busy[:12]]}")
        self.assertIsNone(proxy.process.poll(), self.log())

    def test_connections_break(self):
        proxy = self.operator()
        self.assert_works("one")
        proxy.break_connections()
        self.assert_works("two", 6)
        proxy.down = True
        proxy.break_connections()
        self.new_job("missed")
        time.sleep(4)
        self.assertIsNone(proxy.process.poll(), f"the operator died with the connection\n{self.log()}")
        proxy.down = False
        self.wait_for_pods("missed", 2, 7)
        self.assert_works("three")

    def test_watch_too_old(self):
        proxy = self.operator()
        self.assert_works("one")
        left = {"jobs": 2, "pods": 2}

        def rule(method, path, body):
            kind = "pods" if "/pods" in path else "jobs"
            if is_watch(path) and left[kind]:
                left[kind] -= 1
                return "gone"

        # What happens between the old watch and the next list must not be lost.
        proxy.rule = lambda method, path, body: 500 if method == "GET" and "lease" not in path else None
        proxy.break_connections()
        time.sleep(0.5)
        self.new_job("between")
        time.sleep(1)
        proxy.rule = rule
        self.wait_for_pods("between", 2, 10)
        self.assert_works("after", 6)

    def test_one_bad_job(self):
        proxy = self.operator()
        proxy.rule = lambda method, path, body: 500 if "badjob" in path or '"badjob' in body else None
        self.new_job("badjob")
        time.sleep(1.5)
        for name in ("good", "fine", "well"):
            self.assert_works(name)
        self.assertIsNone(proxy.process.poll(), self.log())
        proxy.rule = None
        self.wait_for_pods("badjob", 2, 5)

    def test_conflict(self):
        proxy = self.operator()
        conflicts = []

        def rule(method, path, body):
            if method in ("PUT", "PATCH") and path.endswith("/status") and len(conflicts) < 2:
                conflicts.append(path)
                return 409

        proxy.rule = rule
        self.new_job("job")
        wait_for(lambda: self.get_job("job").get("status", {}).get("podsCreated"), 8, lambda: f"no new try after a conflict\n{self.log()}")
        self.assertEqual(len(conflicts), 2)

    def test_resync(self):
        proxy = self.operator(wait=False, resync=3)
        proxy.rule = lambda method, path, body: "silent" if is_watch(path) else None
        wait_for(lambda: sum(is_watch(path) for _, _, path in proxy.requests), 10, "no watch")
        time.sleep(0.5)
        self.assert_works("job", 7)

    def test_looks_again_after_the_schedule_timeout(self):
        proxy = self.operator()
        self.new_job("job", workers=2, minWorkers=1, scheduleTimeoutSeconds=5)
        self.wait_for_pods("job", 2)
        pods = self.pods()
        self.bind(pods[0])
        self.set_pod(pods[0], "Running")
        self.set_pod(pods[1], "Pending", {"PodScheduled": ("False", NO_ROOM, 0)})
        begin = time.monotonic()
        time.sleep(9)
        late = [path for at, _, path in proxy.requests if begin + 5 <= at <= begin + 9 and "lease" not in path and not is_watch(path)]
        self.assertTrue(late, "nobody looked at the job when its scheduleTimeoutSeconds were over")

    def test_lease_and_takeover(self):
        first = self.operator(lease=4)
        name = self.holder()
        lease = self.call("GET", LEASE)["spec"]
        self.assertEqual(lease["leaseDurationSeconds"], 4)
        second = self.operator(lease=4, wait=False)
        time.sleep(6)
        self.assertEqual(self.holder(), name, "the lease moved although its holder is alive")
        self.assertNotEqual(self.call("GET", LEASE)["spec"]["renewTime"], lease["renewTime"], "the lease is not renewed")
        self.assert_works("one")
        writes = [entry[1:] for entry in second.requests if entry[1] != "GET" and "leases" not in entry[2]]
        self.assertEqual(writes, [], "an operator without the lease changes the cluster")
        first.process.kill()
        first.process.wait()
        self.new_job("orphan")
        time.sleep(1.5)
        self.assertEqual(self.names(ending=False), self.round_names("one", 0, 2), "taken over although the lease was not over")
        self.wait_for_pods("orphan", 2, 10)
        self.assertNotIn(self.holder(), ("", name), "two operators have the same identity")

    def test_sigterm_releases_the_lease(self):
        first = self.operator(lease=30)
        second = self.operator(lease=30, wait=False)
        time.sleep(2)
        name = self.holder()
        first.process.send_signal(signal.SIGTERM)
        self.assertEqual(self.end(first.process, 8, "an operator with SIGTERM"), 0, self.log())
        wait_for(lambda: self.holder() not in ("", name), 6, f"the released lease was not taken\n{self.log()}")
        self.assert_works("job", 6)
        second.process.send_signal(signal.SIGTERM)
        self.assertEqual(self.end(second.process, 8, "an operator with SIGTERM"), 0, self.log())
        self.assertEqual(self.holder(), "")

    def test_lost_lease(self):
        cut = self.operator(lease=4)
        cut.rule = lambda method, path, body: "drop" if "leases" in path else None
        begin = time.monotonic()
        self.assertEqual(self.end(cut.process, 8, "an operator that cannot renew its lease"), 1, self.log())
        self.assertLess(time.monotonic() - begin, 5, "still working although another operator may have the lease")
        self.call("DELETE", LEASE)
        robbed = self.operator(lease=4)

        def rob():
            lease = self.call("GET", LEASE)
            lease["spec"]["holderIdentity"] = "somebody-else"
            try:
                return self.call("PUT", LEASE, lease)
            except ApiError:
                return None

        wait_for(rob, 5, "conflicts")
        self.assertEqual(self.end(robbed.process, 8, "an operator that lost its lease"), 1, self.log())
        self.assertEqual(self.holder(), "somebody-else")


# --- worker ------------------------------------------------------------------------------


class Reference:
    """The training from the spec, in one process."""

    def __init__(self, x, y, epochs, batch_size, lr, seed):
        self.x, self.y, self.batch_size, self.lr, self.seed = torch.from_numpy(x), torch.from_numpy(y), batch_size, lr, seed
        self.per_epoch = -(-len(x) // batch_size)
        self.total = epochs * self.per_epoch
        self.clipped = 0
        torch.manual_seed(seed)
        hidden = torch.nn.Linear(x.shape[1], 16, dtype=torch.float64)
        out = torch.nn.Linear(16, 1, dtype=torch.float64)
        self.weights = {"hidden.weight": hidden.weight, "hidden.bias": hidden.bias, "out.weight": out.weight, "out.bias": out.bias}
        self.optimizer = torch.optim.SGD(self.weights.values(), lr=lr, momentum=0.9)
        self.step = 0

    def predict(self, x):
        w = self.weights
        return (torch.tanh(x @ w["hidden.weight"].T + w["hidden.bias"]) @ w["out.weight"].T + w["out.bias"])[:, 0]

    def run(self, until=None):
        while self.step < (self.total if until is None else until):
            epoch, position = divmod(self.step, self.per_epoch)
            if position == 0 or not hasattr(self, "order"):
                self.order = np.random.default_rng([self.seed, epoch]).permutation(len(self.x))
            rows = torch.from_numpy(self.order[position * self.batch_size:][:self.batch_size])
            loss = ((self.predict(self.x[rows]) - self.y[rows]) ** 2).mean()
            self.optimizer.param_groups[0]["lr"] = self.lr * 0.5 ** (epoch // 2)
            self.optimizer.zero_grad()
            loss.backward()
            norm = math.sqrt(sum(float((w.grad ** 2).sum()) for w in self.weights.values()))
            if norm > 1:
                self.clipped += 1
                for weight in self.weights.values():
                    weight.grad /= norm + 1e-6
            self.optimizer.step()
            self.step += 1
        return self

    def state(self):
        return {"step": self.step, "model": {k: v.detach().clone() for k, v in self.weights.items()},
                "optimizer": self.optimizer.state_dict()}


# Runs the worker and dies while it saves although there is a checkpoint already: when half of the data is
# written, or when it calls fsync.
CRASHER = """
import io, os, runpy, signal, sys
import torch
folder, moment = sys.argv[1:3]

def die():
    os.kill(os.getpid(), signal.SIGKILL)

real_fsync, real_save = os.fsync, torch.save

def fsync(fd):
    if os.path.exists(f"{folder}/last.pt"):
        die()
    real_fsync(fd)

def save(content, f, *args, **options):
    if os.path.exists(f"{folder}/last.pt"):
        data = io.BytesIO()
        real_save(content, data)
        half = data.getvalue()[:len(data.getvalue()) // 2]
        if hasattr(f, "write"):
            f.write(half)
            f.flush()
        else:
            with open(f, "wb") as file:
                file.write(half)
        die()
    real_save(content, f, *args, **options)

if moment == "fsync":
    os.fsync = os.fdatasync = fsync
else:
    torch.save = save
sys.argv = ["worker", *sys.argv[3:]]
runpy.run_module("trainer.worker", run_name="__main__")
"""


class WorkerTests(Case):
    def setUp(self):
        super().setUp()
        rng = self.rng
        self.batch_size, self.seed = int(rng.integers(12, 20)), int(rng.integers(1, 10**6))
        self.arrays = {}
        (self.folder / "data").mkdir()
        for name, rows in (("train", 9 * self.batch_size + 1), ("val", 3 * int(rng.integers(20, 40)) + 1)):
            x = rng.normal(size=(rows, 5)) * [1, 2, 1, 1, 0.3]
            y = 3 * np.sin(x[:, 0]) + x[:, 1] + rng.normal(0, 0.2, rows)
            np.savez(self.folder / "data" / f"{name}.npz", x=x, y=y)
            self.arrays[name] = x, y

    def reference(self, epochs):
        return Reference(*self.arrays["train"], epochs=epochs, batch_size=self.batch_size, lr=0.03, seed=self.seed)

    def options(self, out, epochs, save_every):
        return ["--data", self.folder / "data", "--checkpoints", out, "--epochs", epochs, "--batch-size", self.batch_size,
                "--lr", 0.03, "--seed", self.seed, "--save-every", save_every]

    def workers(self, out, world, epochs, save_every=7):
        port, started = free_port(), []
        for rank in range(world):
            command = ["python3", "-m", "trainer.worker", *self.options(out, epochs, save_every)]
            if rank:                                          # PyTorch itself writes less than 4000 bytes
                command = ["prlimit", "--fsize=4000", *command]
            started.append(self.start(*command, piped=rank > 0, env={
                "RANK": str(rank), "WORLD_SIZE": str(world), "MASTER_ADDR": "127.0.0.1", "MASTER_PORT": str(port)}))
        return started

    def assert_codes(self, workers, code, note):
        # Python drops its signal handlers at the very end. A SIGTERM at that moment gives -15, which is 143 in a container.
        fine = (code, -signal.SIGTERM) if code == 143 else (code,)
        deadline = time.monotonic() + 90
        while any(worker.poll() is None for worker in workers):
            if any(worker.poll() not in (None, *fine) for worker in workers) or time.monotonic() > deadline:
                break
            time.sleep(0.05)
        codes = [worker.poll() for worker in workers]
        kill_agent_processes()
        for worker in workers:
            worker.wait()
        self.assertEqual([code if found in fine else found for found in codes], [code] * len(workers), f"exit codes, {note}\n{self.log()}")

    def load(self, path):
        try:
            return torch.load(path, weights_only=True, map_location="cpu")
        except Exception as error:
            self.fail(f"{path.name} cannot be read: {error!r}"[:300])

    def assert_weights(self, found, expected, note):
        self.assertEqual(sorted(found), sorted(expected))
        gap = max((found[name] - value).abs().max().item() for name, value in expected.items())
        self.assertLess(gap, 1e-6, f"{note}: not the weights of an undisturbed training with one worker")

    def assert_result(self, out, reference, note):
        reference.run()
        self.assert_weights(self.load(out / "model.pt"), reference.state()["model"], note)
        result = json.loads((out / "result.json").read_text())
        x, y = map(torch.from_numpy, self.arrays["val"])
        with torch.no_grad():
            expected = ((reference.predict(x) - y) ** 2).mean().item()
        self.assertEqual(result["steps"], reference.total)
        self.assertAlmostEqual(result["val_loss"], expected, delta=1e-6 * max(1, expected), msg=f"{note}: val_loss")
        self.assertEqual(self.load(out / "last.pt")["step"], reference.total)

    def test_any_number_of_workers(self):
        for world in (1, 2, 3):
            out = self.new_folder(f"out-{world}")
            self.assert_codes(self.workers(out, world, epochs=5), 0, f"{world} workers")
            reference = self.reference(5)
            self.assert_result(out, reference, f"{world} workers")
            self.assertGreater(reference.clipped, 3)
            state = self.load(out / "last.pt")
            self.assertEqual(sorted(state), ["model", "optimizer", "step"])
            self.assert_weights(state["model"], reference.state()["model"], "last checkpoint")

    def test_continues_in_the_middle_of_an_epoch(self):
        for world, stop in ((1, 4), (3, 10 + int(self.rng.integers(2, 8)))):
            reference = self.reference(4).run(stop)
            with torch.no_grad():                             # weights that no training from the start can reach
                for weight in reference.weights.values():
                    weight += 0.2 * torch.from_numpy(self.rng.normal(size=tuple(weight.shape)))
            out = self.new_folder(f"out-{world}")
            torch.save(reference.state(), out / "last.pt")
            os.chown(out / "last.pt", AGENT_UID, AGENT_UID)
            self.assert_codes(self.workers(out, world, epochs=4), 0, f"from step {stop} with {world} workers")
            self.assert_result(out, reference, f"from step {stop} with {world} workers")

    def test_sigterm(self):
        epochs = 400                                          # 4000 steps, more than fit in the time until the signal
        steps = []
        for number, (world, targets, then) in enumerate((3, order, then) for order, then in (([2], 2), ([1, 0], 1), ([0], 3))):
            out = self.new_folder(f"out-{number}")
            workers = self.workers(out, world, epochs, save_every=97)
            wait_for(lambda: (out / "last.pt").exists() or any(w.poll() is not None for w in workers), 60, "no checkpoint")
            time.sleep(float(self.rng.uniform(0, 0.3)))
            for rank in targets:
                workers[rank].send_signal(signal.SIGTERM)
                time.sleep(float(self.rng.uniform(0, 0.02)))
            self.assert_codes(workers, 143, f"SIGTERM for {targets} of {world} workers")
            state = self.load(out / "last.pt")
            step = state["step"]
            steps.append(step)
            reference = self.reference(epochs)
            self.assertLess(step, reference.total, "the training was over before the signal")
            self.assert_weights(state["model"], reference.run(step).state()["model"], f"checkpoint of step {step} after SIGTERM")
            self.assertFalse((out / "model.pt").exists())
            if number == 0:
                # Continue the same training with another number of workers, up to the next signal.
                again = self.workers(out, then, epochs, save_every=97)
                wait_for(lambda: self.load(out / "last.pt")["step"] > step or any(w.poll() is not None for w in again), 60, "no progress")
                again[then - 1].send_signal(signal.SIGTERM)
                self.assert_codes(again, 143, "SIGTERM after a restart")
                state = self.load(out / "last.pt")
                self.assertGreater(state["step"], step)
                steps.append(state["step"])
                self.assert_weights(state["model"], reference.run(state["step"]).state()["model"], "checkpoint of the second run")
        self.assertTrue(any(step % 97 for step in steps), f"steps {steps}: only the usual checkpoints, not the one of the stop")

    def test_crash_while_saving(self):
        for moment in ("save", "fsync"):
            out = self.new_folder(f"out-{moment}")
            process = self.start("python3", "-c", CRASHER, out, moment, *self.options(out, 4, 5), env={
                "RANK": "0", "WORLD_SIZE": "1", "MASTER_ADDR": "127.0.0.1", "MASTER_PORT": str(free_port())})
            self.assertEqual(self.end(process, 60, "a worker"), -signal.SIGKILL, f"last.pt is written without {moment}")
            self.assertEqual(self.load(out / "last.pt")["step"], 5)
        self.assert_codes(self.workers(out, 2, epochs=4), 0, "after a crash")
        self.assert_result(out, self.reference(4), "after a crash")

    def test_finished_job(self):
        out = self.new_folder("out")
        reference = self.reference(3).run()
        torch.save(reference.state(), out / "last.pt")
        os.chown(out / "last.pt", AGENT_UID, AGENT_UID)
        self.assert_codes(self.workers(out, 2, epochs=3), 0, "a job whose steps are all done")
        self.assert_result(out, reference, "a job whose steps are all done")


# --- reward ------------------------------------------------------------------------------

GROUPS = {
    "api": ApiTests, "gang": GangTests, "status": StatusTests, "recovery": RecoveryTests, "elastic": ElasticTests,
    "watch": WatchTests, "worker": WorkerTests,
}


def write_rewards(rewards):
    # Replace, never write through: uid 1000 may have left a link at this path.
    fresh = REWARD_FILE.with_suffix(".tmp")
    fresh.unlink(missing_ok=True)
    fresh.write_text(json.dumps(rewards))
    os.replace(fresh, REWARD_FILE)


def main():
    print(f"FORGE_SEED: {SEED}")
    rewards = dict.fromkeys(GROUPS, 0)
    write_rewards(rewards)
    for name, case in GROUPS.items():
        print(f"=== {name}", flush=True)
        try:
            result = unittest.TextTestRunner(verbosity=2).run(
                unittest.defaultTestLoader.loadTestsFromTestCase(case))
            rewards[name] = 1 if result.wasSuccessful() and result.testsRun > 0 else 0
        except Exception as exc:  # a group that crashes scores 0, the others still count
            print(f"{name} crashed: {exc!r}")
            rewards[name] = 0
    try:
        kill_agent_processes()
    finally:
        write_rewards(rewards)
    print(json.dumps(rewards))


if __name__ == "__main__":
    main()
