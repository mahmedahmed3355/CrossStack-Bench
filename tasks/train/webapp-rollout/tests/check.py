# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for webapp-rollout, one unittest group per milestone.

The controller belongs to the agent, so it only runs as uid 1000, one step at a time (`--once`), against a Kubernetes API
server that is started here. This file plays the kubelet: it creates pods and sets what their status says, and after
every step it looks at what the controller did. The groups do not depend on each other: in the replicas group all pods have the
current version, and in the other two all pods belong to the app and none has ended.
"""

import http.client
import json
import os
import random
import re
import secrets
import shutil
import signal
import socket
import ssl
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

APP = Path("/app")
TESTS = Path(__file__).resolve().parent
REWARD_FILE = Path("/logs/verifier/reward.json")
AGENT_UID = 1000
SEED = os.environ.get("FORGE_SEED", "0")
GROUP = "web.crossstack.dev"
APPS = f"/apis/{GROUP}/v1"


def seeded(name):
    return random.Random(f"{name}-{SEED}")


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

    def start(self, *command, env=None):
        """Starts a command as uid 1000."""
        with open(self.folder / "log", "ab") as out:
            return subprocess.Popen(
                list(map(str, command)), cwd=APP, user=AGENT_UID, group=AGENT_UID, extra_groups=[],
                start_new_session=True, stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8", "PYTHONPATH": str(APP),
                     "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", **(env or {})})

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
        self.admin, self.controller = secrets.token_hex(16), secrets.token_hex(16)
        (self.folder / "tokens.csv").write_text(
            f'{self.admin},admin,1,"system:masters"\n'
            f'{self.controller},controller,2,"system:masters"\n')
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
        wait_for(lambda: self.answers(f"{APPS}/webapps"), 20, "WebApps are not served")


def stamp(ago=0):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - ago))


class ClusterCase(Case):
    @classmethod
    def setUpClass(cls):
        cls.cluster = Cluster()
        cls.addClassCleanup(cls.cluster.stop)
        cls.cluster.apply(TESTS / "crd.yaml")
        cls.call = cls.cluster.call

    def setUp(self):
        super().setUp()
        for item in self.call("GET", f"{APPS}/webapps")["items"]:
            self.call("DELETE", f"{APPS}/namespaces/{item['metadata']['namespace']}/webapps/{item['metadata']['name']}")
        for pod in self.call("GET", "/api/v1/pods")["items"]:
            self.remove(pod)
        self.namespace = f"team-{secrets.token_hex(4)}"
        self.call("POST", "/api/v1/namespaces", {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": self.namespace}})

    # apps

    def app_path(self, name="web"):
        return f"{APPS}/namespaces/{self.namespace}/webapps/{name}"

    def new_app(self, name="web", **spec):
        spec = {"replicas": 3, "image": "web:v1", **spec}
        return self.call("POST", f"{APPS}/namespaces/{self.namespace}/webapps",
                         {"apiVersion": f"{GROUP}/v1", "kind": "WebApp", "metadata": {"name": name}, "spec": spec})

    def change(self, name="web", **spec):
        return self.call("PATCH", self.app_path(name), {"spec": spec}, "application/merge-patch+json")

    def step(self, times=1):
        for _ in range(times):
            process = self.start("python3", "-m", "controller.main", "--once", env={
                "KUBE_SERVER": f"https://127.0.0.1:{self.cluster.port}", "KUBE_TOKEN": self.cluster.controller})
            self.assertEqual(self.end(process, 60, "controller.main --once"), 0, f"exit code of a step\n{self.log()}")

    # pods

    def pod_path(self, pod):
        return f"/api/v1/namespaces/{pod['metadata']['namespace']}/pods/{pod['metadata']['name']}"

    def pods(self, app="web", image=None):
        """The pods with the label of the app that are not being deleted."""
        found = self.call("GET", f"/api/v1/namespaces/{self.namespace}/pods?labelSelector={GROUP}%2Fapp%3D{app}")["items"]
        return [pod for pod in found if "deletionTimestamp" not in pod["metadata"]
                and image in (None, pod["spec"]["containers"][0]["image"])]

    def names(self, pods):
        return sorted(pod["metadata"]["name"] for pod in pods)

    def run_pod(self, pod, phase="Running", ready=True):
        """Gives the pod a node and says how it is."""
        if not self.call("GET", self.pod_path(pod))["spec"].get("nodeName"):
            self.call("POST", self.pod_path(pod) + "/binding", {
                "apiVersion": "v1", "kind": "Binding", "metadata": {"name": pod["metadata"]["name"]},
                "target": {"apiVersion": "v1", "kind": "Node", "name": "node-1"}})
        return self.call("PATCH", self.pod_path(pod) + "/status", {"status": {"phase": phase, "conditions": [
            {"type": "Ready", "status": str(ready), "lastTransitionTime": stamp()}]}}, "application/merge-patch+json")

    def remove(self, pod):
        try:
            self.call("DELETE", self.pod_path(pod), {"apiVersion": "v1", "kind": "DeleteOptions", "gracePeriodSeconds": 0})
        except ApiError as error:
            if error.code != 404:
                raise

    def running_app(self, name="web", ready=True, **spec):
        """An app whose pods all run already."""
        app = self.new_app(name, **spec)
        self.step()
        pods = self.pods(name)
        self.assertEqual(len(pods), app["spec"]["replicas"], f"pods of a new app\n{self.log()}")
        for pod in pods:
            self.run_pod(pod, ready=ready)
        return app, pods


# --- replicas ----------------------------------------------------------------------------


class ReplicaTests(ClusterCase):
    def test_number_of_pods(self):
        app, pods = self.running_app(replicas=self.rng.randint(2, 5))
        self.step(2)
        self.assertEqual(self.names(self.pods()), self.names(pods), "a healthy app was changed")
        self.change(replicas=7)
        self.step()
        self.assertEqual(len(self.pods()), 7)
        self.change(replicas=0)
        self.step()
        self.assertEqual(self.pods(), [])

    def test_ended_pods_are_replaced(self):
        _, pods = self.running_app(replicas=4)
        self.rng.shuffle(pods)
        self.run_pod(pods[0], "Failed", ready=False)
        self.run_pod(pods[1], "Succeeded", ready=False)
        self.step(2)
        left = self.names(self.pods())
        self.assertEqual(len(left), 6, "two new pods for the two that have ended")
        self.assertLessEqual(set(self.names(pods)), set(left), "ended pods stay for their logs")

    def test_pods_being_deleted_are_replaced(self):
        _, pods = self.running_app(replicas=3)
        self.call("DELETE", self.pod_path(pods[1]))                   # on a node, so it takes some time to stop
        self.step(2)
        self.assertEqual(len(self.pods()), 3)
        self.assertLessEqual({pod["metadata"]["name"] for pod in (pods[0], pods[2])}, set(self.names(self.pods())))

    def test_pods_of_others(self):
        app, pods = self.running_app(replicas=2)
        owner = pods[0]["metadata"]["ownerReferences"][0]
        for name, owners in (("copy", None), ("older-app", [{**owner, "uid": "11111111-2222-3333-4444-555555555555"}])):
            self.call("POST", f"/api/v1/namespaces/{self.namespace}/pods", {
                "apiVersion": "v1", "kind": "Pod",
                "metadata": {"name": name, "labels": pods[0]["metadata"]["labels"], "ownerReferences": owners},
                "spec": {"containers": [{"name": "web", "image": "web:v1"}]}})
        self.remove(pods[0])
        self.step(2)
        self.assertEqual(len(self.pods()), 4, "pods of others were counted")
        self.change(replicas=0)
        self.step(2)
        self.assertEqual(self.names(self.pods()), ["copy", "older-app"])

    def test_who_goes_first(self):
        _, first = self.running_app(replicas=3)
        time.sleep(1.1)
        self.change(replicas=6)
        self.step()
        second = [pod for pod in self.pods() if pod["metadata"]["name"] not in self.names(first)]
        for pod in second:
            self.run_pod(pod)
        self.rng.shuffle(first)
        self.run_pod(first[0], ready=False)                           # running, but not ready
        self.change(replicas=5)
        self.step()
        self.assertEqual(self.names(self.pods()), self.names(first[1:] + second), "the pod that is not ready goes first")
        self.change(replicas=2)
        self.step()
        self.assertEqual(self.names(self.pods()), self.names(first[1:]), "then the newest go")


# --- rollout -----------------------------------------------------------------------------


class RolloutTests(ClusterCase):
    def step(self, times=1):
        """After every step the deleted pods have stopped, because how these count is a matter of the replicas group."""
        for _ in range(times):
            super().step()
            for pod in self.call("GET", f"/api/v1/namespaces/{self.namespace}/pods")["items"]:
                if "deletionTimestamp" in pod["metadata"]:
                    self.remove(pod)

    def follow(self, app, image, becomes_ready=lambda pod: True, limit=40):
        """Does steps, and makes one new pod ready after each. Checks the rules, and returns the number of steps."""
        spec = self.call("GET", self.app_path())["spec"]
        most, least = spec["replicas"] + spec["maxSurge"], spec["replicas"] - spec["maxUnavailable"]
        for count in range(1, limit):
            before = self.pods()
            old = [pod for pod in before if pod["spec"]["containers"][0]["image"] != image]
            self.step()
            after = self.pods()
            self.assertLessEqual(len(after), max(most, len(before)), f"step {count}: more than replicas + maxSurge pods")
            self.assertLessEqual(len(self.pods(image=image)), spec["replicas"], f"step {count}: too many new pods")
            ready = [pod for pod in after if self.is_ready(pod)]
            self.assertGreaterEqual(len(ready), min(least, sum(map(self.is_ready, before))), f"step {count}: too few ready pods")
            if not old and len(after) == spec["replicas"] and all(map(self.is_ready, after)):
                return count
            waiting = [pod for pod in self.pods(image=image) if not self.is_ready(pod) and becomes_ready(pod)]
            if waiting:
                self.run_pod(waiting[0])
            elif self.names(before) == self.names(after):
                return None
        self.fail(f"the rollout is not done after {limit} steps")

    def is_ready(self, pod):
        return any(c["type"] == "Ready" and c["status"] == "True" for c in pod["status"].get("conditions", []))

    def test_rules(self):
        for surge, unavailable in ((1, 0), (0, 1), (2, 1)):
            app, _ = self.running_app(replicas=4, maxSurge=surge, maxUnavailable=unavailable)
            self.change(image="web:v2")
            steps = self.follow(app, "web:v2")
            self.assertIsNotNone(steps, f"the rollout stops with maxSurge={surge}, maxUnavailable={unavailable}")
            self.assertLessEqual(steps, 11)
            self.call("DELETE", self.app_path())
            for pod in self.pods():
                self.remove(pod)

    def test_as_fast_as_allowed(self):
        app, old = self.running_app(replicas=6, maxSurge=2, maxUnavailable=1)
        self.change(image="web:v2")
        self.step()
        self.assertEqual((len(self.pods(image="web:v1")), len(self.pods(image="web:v2"))), (5, 2))
        for pod in self.pods(image="web:v2"):
            self.run_pod(pod)
        self.step()
        self.assertEqual((len(self.pods(image="web:v1")), len(self.pods(image="web:v2"))), (3, 3))

    def test_broken_version_and_back(self):
        app, old = self.running_app(replicas=3, maxSurge=1, maxUnavailable=0)
        self.change(image="web:broken")
        self.assertIsNone(self.follow(app, "web:broken", becomes_ready=lambda pod: False))
        self.assertEqual(self.names(self.pods(image="web:v1")), self.names(old), "the old pods must stay")
        for pod in self.pods(image="web:broken"):
            self.run_pod(pod, ready=False)                            # Running, but it never gets ready
        self.step(2)
        self.assertEqual(self.names(self.pods(image="web:v1")), self.names(old), "the old pods must stay")
        self.change(image="web:v1")
        self.step(2)
        self.assertEqual(self.names(self.pods()), self.names(old), "the pods of the earlier version are used again")

    def test_old_pods_that_are_not_ready(self):
        app, old = self.running_app(replicas=4, maxSurge=1, maxUnavailable=0)
        for pod in old[:2]:
            self.run_pod(pod, ready=False)
        self.change(image="web:v2")
        self.step()
        self.assertEqual(self.names(self.pods(image="web:v1")), self.names(old[2:]))
        self.assertIsNotNone(self.follow(app, "web:v2"))

    def test_what_makes_a_new_version(self):
        app, pods = self.running_app(replicas=2, env=[{"name": "A", "value": "1"}])
        self.change(maxSurge=2, maxUnavailable=1)
        self.step()
        self.assertEqual(self.names(self.pods()), self.names(pods), "maxSurge is not part of the pods")
        self.change(replicas=3)
        self.step()
        self.assertLessEqual(set(self.names(pods)), set(self.names(self.pods())), "replicas is not part of the pods")
        for pod in self.pods():
            self.run_pod(pod)
        self.change(env=[{"name": "A", "value": "2"}])
        for _ in range(6):
            self.step()
            for pod in self.pods():
                self.run_pod(pod)
        values = [pod["spec"]["containers"][0]["env"] for pod in self.pods()]
        self.assertEqual(values, [[{"name": "A", "value": "2"}]] * 3, "a change of env needs new pods")

    def test_scaled_during_a_rollout(self):
        app, old = self.running_app(replicas=5, maxSurge=1, maxUnavailable=0)
        self.change(image="web:v2")
        for _ in range(3):
            self.step()
            for pod in self.pods(image="web:v2"):
                self.run_pod(pod)
        self.assertGreater(len(self.pods(image="web:v2")), 1)
        self.assertGreater(len(self.pods(image="web:v1")), 0)
        self.change(replicas=1)
        self.step(2)
        self.assertIsNotNone(self.follow(app, "web:v2"))
        self.assertEqual((len(self.pods(image="web:v1")), len(self.pods(image="web:v2"))), (0, 1))


# --- status ------------------------------------------------------------------------------


class StatusTests(ClusterCase):
    def assert_status(self, available, progressing, **expected):
        status = self.call("GET", self.app_path()).get("status", {})
        self.assertEqual({key: status.get(key) for key in expected}, expected, f"status\n{self.log()}")
        found = {c["type"]: c["status"] for c in status["conditions"]}
        self.assertEqual(found, {"Available": str(available), "Progressing": str(progressing)})
        self.assertEqual(len(status["conditions"]), 2)
        return {c["type"]: c["lastTransitionTime"] for c in status["conditions"]}

    def test_counts(self):
        _, pods = self.running_app(replicas=3, maxUnavailable=1, ready=False)
        self.step()
        self.assert_status(False, True, replicas=3, updatedReplicas=3, readyReplicas=0, observedGeneration=1)
        self.run_pod(pods[0])
        self.step()
        self.assert_status(False, True, replicas=3, readyReplicas=1)
        self.run_pod(pods[1])
        self.step()
        self.assert_status(True, True, replicas=3, readyReplicas=2)
        self.run_pod(pods[2])
        self.step()
        self.assert_status(True, False, replicas=3, updatedReplicas=3, readyReplicas=3)

    def test_two_versions(self):
        """Also with pods of an old version that no rollout would have left like this."""
        app, pods = self.running_app(replicas=2, maxSurge=2)
        self.step()
        for pod in pods:
            self.call("PATCH", self.pod_path(pod), {"metadata": {"labels": {f"{GROUP}/revision": "older"}}}, "application/merge-patch+json")
        self.step()
        self.assert_status(True, True, replicas=2, updatedReplicas=0, readyReplicas=2)

    def test_written_only_with_news(self):
        _, pods = self.running_app(replicas=2)
        self.step(2)
        version = self.call("GET", self.app_path())["metadata"]["resourceVersion"]
        time.sleep(1.1)
        self.step(2)
        self.assertEqual(self.call("GET", self.app_path())["metadata"]["resourceVersion"], version,
                         "the status was written although nothing had changed")

    def test_transition_times(self):
        _, pods = self.running_app(replicas=2)
        self.step()
        first = self.assert_status(True, False)
        time.sleep(2.1)
        self.change(maxSurge=3)
        self.step()
        self.assertEqual(self.assert_status(True, False, observedGeneration=2), first, "times of conditions that did not change")
        self.run_pod(pods[0], ready=False)
        self.step()
        second = self.assert_status(False, True, readyReplicas=1)
        self.assertGreater(second["Available"], first["Available"])
        self.assertGreater(second["Progressing"], first["Progressing"])

    def test_no_replicas(self):
        self.new_app(replicas=0)
        self.step()
        self.assert_status(True, False, replicas=0, updatedReplicas=0, readyReplicas=0, observedGeneration=1)


# --- reward ------------------------------------------------------------------------------

GROUPS = {"replicas": ReplicaTests, "rollout": RolloutTests, "status": StatusTests}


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
