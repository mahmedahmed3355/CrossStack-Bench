# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for model-serving, one unittest group per milestone.

The code under /app belongs to the agent, so it never runs inside this process: it runs as
uid 1000 in a child process, and everything owned by that uid is killed between tests and
before the reward is written. The inputs, and one of the two weights files, are made up fresh
on every run; the expected predictions come from the forward pass in this file.
"""

import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import torch
import torch.nn.functional as F

APP = Path("/app")
TESTS = Path(__file__).resolve().parent
REWARD_FILE = Path("/logs/verifier/reward.json")
AGENT_UID = 1000
FEATURES = 6
MAX_STEPS = 512
MAX_ITEMS = 64
SEED = int(os.environ.get("CHECK_SEED") or int.from_bytes(os.urandom(4), "big"))   # rerun one: CHECK_SEED=
RNG = torch.Generator().manual_seed(SEED)
torch.set_num_threads(1)


# --- weights, inputs and the reference ---------------------------------------------------


def shipped_weights():
    return torch.load(TESTS / "classifier.pt", weights_only=True)


def fresh_weights(prefix, classes=5, hidden=32):
    """Random weights in the format of SPEC.md, large enough to give varied predictions."""
    def normal(*shape, scale):
        return torch.randn(*shape, generator=RNG) * scale

    return {
        "state_dict": {
            "conv.weight": normal(hidden, FEATURES, 3, scale=0.3),
            "conv.bias": normal(hidden, scale=0.3),
            "dense.weight": normal(hidden, hidden, scale=0.3),
            "dense.bias": normal(hidden, scale=0.3),
            "out.weight": normal(classes, hidden, scale=0.4),
            "out.bias": normal(classes, scale=0.3),
        },
        "mean": normal(FEATURES, scale=20.0),
        "std": 0.5 + 5 * torch.rand(FEATURES, generator=RNG),
        "labels": [f"{prefix}{i}" for i in range(classes)],
    }


def make_window(weights, steps):
    """Readings around a random operating point, so a window's own mean is not `mean`."""
    offset = 1.2 * torch.randn(FEATURES, generator=RNG)
    noise = 0.6 * torch.randn(steps, FEATURES, generator=RNG)
    values = weights["mean"] + weights["std"] * (offset + noise)
    return [[round(v, 4) for v in row] for row in values.tolist()]


def reference(weights, window, own_stats=False):
    """The probabilities of SPEC.md for one window. own_stats: with the shipped bug's normalization
    (each window by its own statistics), so a check can stay independent of the inference milestone."""
    state = weights["state_dict"]
    x = torch.tensor(window)
    if own_stats:
        x = (x - x.mean(0)) / (x.std(0, unbiased=False) + 1e-6)
    else:
        x = (x - weights["mean"]) / weights["std"]
    h = torch.relu(F.conv1d(x.T[None], state["conv.weight"], state["conv.bias"], padding=1))
    h = h.mean(dim=2)
    h = torch.relu(F.linear(h, state["dense.weight"], state["dense.bias"]))
    return F.linear(h, state["out.weight"], state["out.bias"]).softmax(1)[0].tolist()


# --- processes ---------------------------------------------------------------------------


def agent_pids():
    pids = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            status = (entry / "status").read_text()
        except OSError:
            continue
        fields = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
        if fields["State"].split()[0] != "Z" and str(AGENT_UID) in fields["Uid"].split():
            pids.append(int(entry.name))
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


# Runs in the child and answers one JSON request per line, through FastAPI's TestClient.
# argv[1] is "1" to switch dropout off, whatever mode the model is in. Next to each response it
# reports how often the convolution ran and whether an autograd graph was built.
CLIENT_SOURCE = """
import json, os, sys
replies = os.fdopen(os.dup(1), "w")
os.dup2(2, 1)
import torch
torch.set_num_threads(1)
if sys.argv[1] == "1":
    torch.nn.functional.dropout = lambda input, *args, **kwargs: input
seen = {}
def watch(module, args, output):
    if isinstance(module, torch.nn.Conv1d):
        seen["passes"] += 1
    if isinstance(output, torch.Tensor) and output.requires_grad:
        seen["graph"] = True
torch.nn.modules.module.register_module_forward_hook(watch)
from fastapi.testclient import TestClient
from serving.main import app
with TestClient(app, raise_server_exceptions=False) as client:
    for line in sys.stdin:
        path, body = json.loads(line)
        seen.update(passes=0, graph=False)
        response = client.post(path, json=body)
        try:
            payload = response.json()
        except ValueError:
            payload = None
        replies.write(json.dumps([response.status_code, payload, seen]) + "\\n")
        replies.flush()
"""


class MilestoneTests(unittest.TestCase):
    """A scratch directory that uid 1000 can use, and no leftovers from other tests."""

    def setUp(self):
        kill_agent_processes()
        self.workdir = Path(tempfile.mkdtemp(prefix="serving-check-"))
        self.addCleanup(shutil.rmtree, self.workdir, ignore_errors=True)
        self.addCleanup(kill_agent_processes)
        self.workdir.chmod(0o755)
        self.model_file = self.workdir / "weights.pt"

    def install(self, weights):
        """Put a weights file in place in one step, like a deployment would."""
        fresh = self.workdir / "weights.tmp"
        torch.save(weights, fresh)
        fresh.chmod(0o644)
        os.replace(fresh, self.model_file)

    def popen(self, command, **options):
        return subprocess.Popen(
            command, cwd=APP, user=AGENT_UID, group=AGENT_UID, extra_groups=[],
            start_new_session=True,
            env={
                "PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8",
                "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONWARNINGS": "ignore", "OMP_NUM_THREADS": "1",
                "MODEL_PATH": str(self.model_file),
            },
            **options,
        )

    def assert_prediction(self, prediction, expected, labels, tolerance=1e-4):
        """`expected` are probabilities; the label only counts when it is not a near tie."""
        actual = prediction["probabilities"]
        self.assertEqual(len(actual), len(expected))
        worst = max(abs(a - e) for a, e in zip(actual, expected))
        self.assertTrue(worst <= tolerance, f"probabilities are off by up to {worst}")
        first, second = sorted(expected, reverse=True)[:2]
        if first - second > 10 * tolerance:
            self.assertEqual(prediction["label"], labels[expected.index(first)])


class Client:
    """The app in a child process, driven through TestClient."""

    def __init__(self, test, *, without_dropout):
        self.proc = test.popen(
            ["python3", "-c", CLIENT_SOURCE, "1" if without_dropout else "0"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
        test.addCleanup(self.close)

    def post(self, path, body):
        """The JSON response and what the hooks saw. Anything but a 200 fails the test."""
        timer = threading.Timer(40, self.proc.kill)
        timer.start()
        try:
            self.proc.stdin.write(json.dumps([path, body]) + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
        except BrokenPipeError:
            line = ""
        finally:
            timer.cancel()
        if not line:
            raise AssertionError(f"the app crashed or hung on POST {path}")
        status, payload, seen = json.loads(line)
        if status != 200:
            raise AssertionError(f"POST {path} returned {status}: {payload}")
        return payload, seen

    def close(self):
        self.proc.kill()
        self.proc.wait()
        self.proc.stdout.close()
        try:
            self.proc.stdin.close()
        except BrokenPipeError:
            pass


# --- milestone 1: inference --------------------------------------------------------------


class InferenceTests(MilestoneTests):
    """Only /predict, one valid window at a time."""

    def check_weights(self, weights):
        self.install(weights)
        client = Client(self, without_dropout=False)
        for steps in (1, 2, 5, 17, 40, 90, 200):
            window = make_window(weights, steps)
            with self.subTest(steps=steps):
                prediction, seen = client.post("/predict", {"readings": window})
                self.assert_prediction(prediction, reference(weights, window), weights["labels"])
                self.assertFalse(seen["graph"], "an autograd graph was built")
        for _ in range(5):
            again, _ = client.post("/predict", {"readings": window})
            self.assertEqual(again, prediction, "the same request got another prediction")

    def test_shipped_weights(self):
        self.check_weights(shipped_weights())

    def test_fresh_weights(self):
        self.check_weights(fresh_weights("class-"))


# --- milestone 2: batching ---------------------------------------------------------------


class BatchingTests(MilestoneTests):
    """/predict/batch against /predict of the same service.

    No expected values, and dropout is switched off from outside, so this group does not
    depend on the inference milestone.
    """

    def setUp(self):
        super().setUp()
        self.weights = fresh_weights("class-")
        self.install(self.weights)
        self.client = Client(self, without_dropout=True)

    def check_batch(self, lengths):
        windows = [make_window(self.weights, steps) for steps in lengths]
        items = [{"readings": window} for window in windows]
        batch, seen = self.client.post("/predict/batch", {"items": items})
        self.assertEqual(len(batch["predictions"]), len(windows))
        self.assertLessEqual(seen["passes"], 1, "more than one forward pass for a batch")
        for index, (window, item, prediction) in enumerate(zip(windows, items, batch["predictions"])):
            with self.subTest(lengths=lengths, index=index):
                alone, _ = self.client.post("/predict", item)
                self.assert_prediction(
                    prediction, alone["probabilities"], self.weights["labels"])
                # Matching /predict is not enough: both could return the same made-up numbers. The
                # batch must be the model's output, with either normalization.
                candidates = [reference(self.weights, window),
                              reference(self.weights, window, own_stats=True)]
                self.assertTrue(
                    any(max(abs(a - e) for a, e in zip(prediction["probabilities"], c)) <= 1e-4
                        for c in candidates),
                    "the batch predictions do not come from the model")

    def test_same_length(self):
        self.check_batch([12] * 6)

    def test_different_lengths(self):
        self.check_batch([3, 40, 1, 17, 40, 8, 2])
        self.check_batch([1, 2, 3, 4, 5, 6])
        self.check_batch([150, 2])

    def test_random_lengths(self):
        for _ in range(3):
            self.check_batch(torch.randint(1, 60, (10,), generator=RNG).tolist())

    def test_single_item(self):
        self.check_batch([9])


# --- milestone 3: api --------------------------------------------------------------------


class ApiTests(MilestoneTests):
    """The real server, started with the command of SPEC.md.

    Looks at status codes, the shape of answers and label names, never at the numbers, so this
    group does not depend on the other two.
    """

    def setUp(self):
        super().setUp()
        self.weights = fresh_weights("old-")
        self.install(self.weights)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.start_server()

    def start_server(self):
        self.server = self.popen(
            ["python3", "-m", "uvicorn", "serving.main:app",
             "--host", "127.0.0.1", "--port", str(self.port), "--no-access-log"],
            stdin=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 40
        while self.call("GET", "/health")[0] != 200:
            if self.server.poll() is not None or time.monotonic() > deadline:
                raise AssertionError("the service did not start")
            time.sleep(0.1)

    def stop_server(self):
        kill_agent_processes()
        self.server.wait()

    def call(self, method, path, body=None):
        """Status and JSON body, or (None, None) when nothing answers in time."""
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode()
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.request(method, path, body, {"Content-Type": "application/json"})
            response = connection.getresponse()
            status, data = response.status, response.read()
        except (OSError, http.client.HTTPException):
            return None, None
        finally:
            connection.close()
        try:
            return status, json.loads(data)
        except ValueError:
            return status, None

    def window(self, steps=8):
        return make_window(self.weights, steps)

    def assert_answer(self, window, prefix="old-"):
        status, prediction = self.call("POST", "/predict", {"readings": window})
        self.assertEqual(status, 200)
        self.assertTrue(prediction["label"].startswith(prefix), prediction["label"])
        self.assertEqual(len(prediction["probabilities"]), 5)

    def test_invalid_requests_get_422(self):
        good = self.window()
        step = good[0]
        bad_windows = {
            "no steps": [],
            "too many steps": self.window(MAX_STEPS + 1),
            "far too many steps": [step] * 5000,
            "five values": [step[:5]] * 4,
            "seven values": [step + [1.0]] * 4,
            "ragged": good[:3] + [step[:4]],
            "empty step": good[:2] + [[]],
            "flat list": step,
            "too deep": [good],
            "word": good[:2] + [step[:5] + ["high"]],
            "numeric string": good[:2] + [step[:5] + ["1.5"]],
            "null value": good[:2] + [step[:5] + [None]],
            "string": "readings",
            "number": 3,
            "null": None,
            "object": {"0": step},
        }
        # Written by hand: these are not what json.dumps produces.
        infinite = b'{"readings": [[1, 2, 3, 4, 5, 1e999]]}'
        single = {name: {"readings": window} for name, window in bad_windows.items()}
        single |= {
            "no field": {}, "wrong field": {"reading": good}, "a list": [good],
            "infinite": infinite, "cut off": b'{"readings": [[1, 2', "not json": b"hello",
        }
        batch = {
            f"item: {name}": {"items": [{"readings": good}, {"readings": window}]}
            for name, window in bad_windows.items()
        }
        batch |= {
            "no items": {"items": []},
            "too many items": {"items": [{"readings": good}] * (MAX_ITEMS + 1)},
            "items is an object": {"items": {"readings": good}},
            "items is null": {"items": None},
            "item is a window": {"items": [good]},
            "no field": {},
            "infinite": b'{"items": [' + infinite + b"]}",
            "not json": b"{",
        }
        for path, bodies in (("/predict", single), ("/predict/batch", batch)):
            for name, body in bodies.items():
                with self.subTest(path=path, body=name):
                    self.assertEqual(self.call("POST", path, body)[0], 422)
        self.assertIsNone(self.server.poll(), "the service stopped")
        self.assert_answer(good)

    def test_limits_are_inclusive(self):
        self.assert_answer(self.window(1))
        self.assert_answer(self.window(MAX_STEPS))
        self.assert_answer([[1, 2, 3, 4, 5, 6]])
        items = [{"readings": self.window(1 + i % 7)} for i in range(MAX_ITEMS)]
        status, body = self.call("POST", "/predict/batch", {"items": items})
        self.assertEqual(status, 200)
        self.assertEqual(len(body["predictions"]), MAX_ITEMS)

    def test_weights_are_read_once_at_startup(self):
        self.install(fresh_weights("new-"))
        self.assert_answer(self.window())
        self.model_file.unlink()
        self.assert_answer(self.window())

        self.install(fresh_weights("new-"))
        self.stop_server()
        self.start_server()
        self.assert_answer(self.window(), prefix="new-")

    def test_load(self):
        started = time.monotonic()
        for _ in range(50):
            self.assert_answer(self.window(30))
        self.assertLess(time.monotonic() - started, 20, "50 requests in a row are too slow")

        bodies = [{"readings": self.window(1 + i % 50)} for i in range(80)]
        with ThreadPoolExecutor(8) as pool:
            statuses = list(pool.map(lambda b: self.call("POST", "/predict", b)[0], bodies))
        self.assertEqual(statuses, [200] * len(bodies))


# --- reward ------------------------------------------------------------------------------

GROUPS = {"inference": InferenceTests, "batching": BatchingTests, "api": ApiTests}


def write_rewards(rewards):
    # Replace, never write through: uid 1000 may have left a link at this path.
    fresh = REWARD_FILE.with_suffix(".tmp")
    fresh.unlink(missing_ok=True)
    fresh.write_text(json.dumps(rewards))
    os.replace(fresh, REWARD_FILE)


def main():
    print(f"seed of the generated inputs: {SEED}")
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
