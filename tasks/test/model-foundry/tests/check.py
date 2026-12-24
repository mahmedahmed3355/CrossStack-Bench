# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for model-foundry, one unittest group per milestone.

The code under /app belongs to the agent, so it never runs inside this process: it runs as
uid 1000 in child processes, and everything owned by that uid is killed between tests and
before the reward is written. Every group brings what it needs from the other areas (registry
files written by hand, a stand-in for the training command), so no group depends on another
milestone. Data and weights are made up fresh on every run; CHECK_SEED repeats one.
"""

import hashlib
import http.client
import json
import math
import os
import random
import re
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

import redis
import torch
import torch.nn.functional as F

APP = Path("/app")
REWARD_FILE = Path("/logs/verifier/reward.json")
AGENT_UID = 1000
SEED = int(os.environ.get("CHECK_SEED") or int.from_bytes(os.urandom(4), "big"))
RNG = random.Random(SEED)
TORCH_RNG = torch.Generator().manual_seed(SEED)
FEATURES = ["zeta", "alpha", "mid", "beta", "omega"]   # on purpose not in alphabetical order
torch.set_num_threads(1)


# --- processes ---------------------------------------------------------------------------


def process_status(pid):
    """State letter and uids of a process, or (None, []) if it is gone."""
    try:
        status = Path(f"/proc/{pid}/status").read_text()
    except OSError:
        return None, []
    fields = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
    return fields["State"].split()[0], fields["Uid"].split()


def is_alive(pid):
    return process_status(pid)[0] not in (None, "Z")


def agent_pids():
    pids = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            state, uids = process_status(entry.name)
            if state not in (None, "Z") and str(AGENT_UID) in uids:
                pids.append(int(entry.name))
    return pids


def kill_agent_processes():
    deadline = time.monotonic() + 10
    while pids := agent_pids():
        for pid in pids:
            send_signal(pid, signal.SIGKILL)
        if time.monotonic() > deadline:
            raise RuntimeError("could not stop the processes of uid 1000")
        time.sleep(0.05)


def send_signal(pid, number):
    try:
        os.kill(pid, number)
    except ProcessLookupError:
        pass


def wait_for(condition, timeout, interval=0.05):
    """The first true value of `condition()`, or its last value after `timeout` seconds."""
    deadline = time.monotonic() + timeout
    while True:
        value = condition()
        if value or time.monotonic() > deadline:
            return value
        time.sleep(interval)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class MilestoneTests(unittest.TestCase):
    """A scratch directory that uid 1000 can use, and no leftovers from other tests."""

    def setUp(self):
        kill_agent_processes()
        self.workdir = Path(tempfile.mkdtemp(prefix="foundry-check-"))
        self.addCleanup(shutil.rmtree, self.workdir, ignore_errors=True)
        self.addCleanup(kill_agent_processes)
        self.data_dir = self.workdir / "data"
        self.data_dir.mkdir()
        self.settings = {"DATA_DIR": str(self.data_dir)}
        self.give_away(self.workdir)

    def give_away(self, *paths):
        """Hand files and folders over to uid 1000."""
        for path in paths:
            for item in (path, *path.rglob("*")) if path.is_dir() else (path,):
                os.chown(item, AGENT_UID, AGENT_UID)

    def as_agent(self, **settings):
        return dict(
            cwd=APP, user=AGENT_UID, group=AGENT_UID, extra_groups=[], start_new_session=True,
            env={
                "PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(self.workdir),
                "LANG": "C.UTF-8", "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONWARNINGS": "ignore", "OMP_NUM_THREADS": "1",
                **self.settings, **settings,
            },
        )

    def popen(self, command, **settings):
        """A background process; its output goes to the check log."""
        return subprocess.Popen(command, stdin=subprocess.DEVNULL, **self.as_agent(**settings))

    def run_agent(self, command, timeout=60, **settings):
        """Run to the end. Output goes through files: background children may keep it open."""
        folder = Path(tempfile.mkdtemp(prefix="foundry-out-"))
        try:
            with open(folder / "out", "wb") as out, open(folder / "err", "wb") as err:
                process = subprocess.Popen(
                    command, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                    **self.as_agent(**settings))
                try:
                    code = process.wait(timeout)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    raise AssertionError(f"no end after {timeout} s: {command}") from None
            return (code, (folder / "out").read_text(errors="replace"),
                    (folder / "err").read_text(errors="replace"))
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    # Redis

    def start_redis(self, port=None):
        self.settings["REDIS_PORT"] = str(port or free_port())
        folder = self.workdir / "redis"
        folder.mkdir(exist_ok=True)
        self.give_away(folder)
        self.redis_process = subprocess.Popen(
            ["redis-server", "--port", self.settings["REDIS_PORT"], "--bind", "127.0.0.1",
             "--save", "", "--appendonly", "yes", "--dir", str(folder)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, **self.as_agent())
        self.redis = self.redis_client(self.settings["REDIS_PORT"])
        self.assertTrue(wait_for(self.redis_answers, 10), "the Redis of the test did not start")

    def redis_client(self, port):
        client = redis.Redis(host="127.0.0.1", port=int(port), decode_responses=True,
                             socket_timeout=2)
        self.addCleanup(client.close)
        return client

    def redis_answers(self):
        try:
            return self.redis.ping()
        except redis.RedisError:
            return False

    def stop_redis(self):
        self.redis_process.terminate()
        self.redis_process.wait(10)

    # HTTP

    def call(self, method, path, body=None, headers=None, timeout=15):
        """Status, JSON body and headers; the status is None when nothing answers."""
        connection = http.client.HTTPConnection(
            "127.0.0.1", int(self.settings["API_PORT"]), timeout=timeout)
        try:
            connection.request(method, path, None if body is None else json.dumps(body),
                               {"Content-Type": "application/json", **(headers or {})})
            response = connection.getresponse()
            status, data, received = response.status, response.read(), response.headers
        except (OSError, http.client.HTTPException):
            return None, None, {}
        finally:
            connection.close()
        try:
            return status, json.loads(data), received
        except ValueError:
            return status, None, received

    def start_api(self, command=None):
        self.settings["API_PORT"] = str(free_port())
        command = command or ["python3", "-m", "uvicorn", "foundry.api.main:app", "--host",
                              "127.0.0.1", "--port", self.settings["API_PORT"],
                              "--no-access-log", "--log-level", "warning"]
        self.api = self.popen(command)
        up = wait_for(lambda: self.api.poll() is not None
                      or self.call("GET", "/healthz")[0] == 200, 40, 0.1)
        self.assertTrue(up and self.api.poll() is None, "the API did not start")

    def stop_api(self):
        os.killpg(self.api.pid, signal.SIGKILL)
        self.api.wait()

    # The registry, written by hand as docs/REGISTRY.md says

    def put_version(self, name, version, content, val_loss=0.5, sha256=None):
        """Publish `content` (bytes, or weights) as a finished version."""
        if isinstance(content, dict):
            file = self.workdir / "weights.tmp"
            torch.save(content, file)
            content = file.read_bytes()
        folder = self.data_dir / "registry/models" / name / "versions" / str(version)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "model.pt").write_bytes(content)
        (folder / "manifest.json").write_text(json.dumps({
            "name": name, "version": version, "created_at": time.time(),
            "sha256": sha256 or hashlib.sha256(content).hexdigest(), "size": len(content),
            "metrics": {} if val_loss is None else {"val_loss": val_loss},
        }))
        self.give_away(self.data_dir)

    def put_production(self, name, version, history=()):
        pointer = self.data_dir / "registry/models" / name / "production.json"
        fresh = pointer.with_name(".pointer.tmp")
        fresh.write_text(json.dumps({"version": version, "history": list(history)}))
        self.give_away(fresh)
        os.replace(fresh, pointer)

    def assert_close(self, actual, expected, tolerance, what):
        self.assertEqual(len(actual), len(expected), f"number of values: {what}")
        worst = max((abs(a - e) for a, e in zip(actual, expected)), default=0)
        self.assertTrue(worst <= tolerance, f"{what}: off by up to {worst}")


# --- milestone 1: training ---------------------------------------------------------------


def make_churn_rows(count):
    """Rows whose validation part is shifted, and has equal rows with different targets."""
    rows = []
    for index in range(count):
        shift = 1.5 * index / count
        x = [RNG.gauss(20 + 10 * shift, 6), RNG.gauss(-3, 0.5), RNG.expovariate(0.2),
             float(RNG.choice([0, 1, 2])), RNG.gauss(shift, 1)]
        logit = 0.15 * (x[0] - 25) - 1.2 * (x[1] + 3) + 0.5 * x[3] - 0.1 * x[2]
        rows.append([round(v, 4) for v in x] + [int(RNG.random() < 1 / (1 + math.exp(-logit)))])
    for group in range(3):
        first = count - 40 + 12 * group
        for index in range(12):
            rows[first + index] = [*rows[first][:-1], int(index < 6)]
    return rows


def reference_auc(scores, targets):
    scores = [round(score, 4) for score in scores]
    pairs = [(p, n) for p, t in zip(scores, targets) if t for n, u in zip(scores, targets) if not u]
    return sum(1.0 if p > n else 0.5 if p == n else 0.0 for p, n in pairs) / len(pairs)


def reference_training(config, rows):
    """A run as docs/TRAINING.md describes it."""
    table = torch.tensor([[float(v) for v in row] for row in rows])
    x, y = table[:, :-1], table[:, -1]
    split = len(x) - int(len(x) * config["val_fraction"])
    mean, std = x[:split].mean(0), x[:split].std(0)
    x = (x - mean) / std

    torch.manual_seed(config["seed"])
    first = torch.nn.Linear(x.shape[1], config["hidden"])
    second = torch.nn.Linear(config["hidden"], 1)
    params = {"hidden.weight": first.weight, "hidden.bias": first.bias,
              "out.weight": second.weight, "out.bias": second.bias}

    def forward(weights, inputs, dropout):
        h = torch.relu(F.linear(inputs, weights["hidden.weight"], weights["hidden.bias"]))
        if dropout:
            h = F.dropout(h, config["dropout"], training=True)
        return F.linear(h, weights["out.weight"], weights["out.bias"]).squeeze(1)

    optimizer = torch.optim.AdamW([
        {"params": [first.weight, second.weight], "weight_decay": config["weight_decay"]},
        {"params": [first.bias, second.bias], "weight_decay": 0.0},
    ], lr=config["lr"])
    total = config["epochs"] * math.ceil(split / config["batch_size"])
    ema = {k: v.detach().clone() for k, v in params.items()}
    update, history, best = 0, [], None
    for epoch in range(config["epochs"]):
        generator = torch.Generator().manual_seed(config["seed"] + epoch)
        loss_sum = 0.0
        for index in torch.randperm(split, generator=generator).split(config["batch_size"]):
            for group in optimizer.param_groups:
                group["lr"] = config["lr"] * (1 - update / total)
            loss = F.binary_cross_entropy_with_logits(forward(params, x[index], True), y[index])
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            update += 1
            decay = config["ema_decay"]
            ema = {k: decay * ema[k] + (1 - decay) * v.detach() for k, v in params.items()}
            loss_sum += loss.item() * len(index)
        with torch.no_grad():
            logits = forward(ema, x[split:], False)
        val_loss = F.binary_cross_entropy_with_logits(logits, y[split:]).item()
        history.append({"epoch": epoch, "train_loss": loss_sum / split, "val_loss": val_loss,
                        "val_auc": reference_auc(logits.tolist(), y[split:].tolist())})
        if best is None or val_loss < history[best[0]]["val_loss"]:
            best = (epoch, ema)
    return {"epochs": history, "best_epoch": best[0], "updates": total, "weights": best[1],
            "mean": mean, "std": std}


READ_MODELS = """
import json, sys, torch
result = []
for path in sys.argv[2:]:
    saved = torch.load(path, weights_only=True)
    result.append({
        "features": list(saved["features"]), "mean": saved["mean"].tolist(), "std": saved["std"].tolist(),
        "weights": {k: v.flatten().tolist() for k, v in saved["state_dict"].items()}})
json.dump(result, open(sys.argv[1], "w"))
"""


class TrainingTests(MilestoneTests):
    BASE = {"val_fraction": 0.25, "epochs": 8, "batch_size": 24, "hidden": 20, "dropout": 0.3,
            "lr": 0.05, "weight_decay": 0.1, "ema_decay": 0.8, "checkpoint_every": 7}

    @classmethod
    def setUpClass(cls):
        """A dataset and config whose best epoch lies clearly in the middle of the run."""
        for _ in range(200):
            rows = make_churn_rows(330)
            config = {**cls.BASE, "seed": RNG.randrange(10_000)}
            expected = reference_training(config, rows)
            losses = sorted(e["val_loss"] for e in expected["epochs"])
            if 1 <= expected["best_epoch"] <= 5 and losses[1] - losses[0] > 1e-3:
                break
        cls.rows, cls.config, cls.expected = rows, config, expected

    def setUp(self):
        super().setUp()
        data = self.workdir / "train.csv"
        data.write_text("\n".join(
            ",".join(map(str, row)) for row in [[*FEATURES, "churned"], *self.rows]) + "\n")
        self.config_file = self.workdir / "config.json"
        self.config_file.write_text(json.dumps({**self.config, "data": str(data)}))

    def command(self, out, *flags):
        return ["python3", "-m", "foundry.training", "--config", str(self.config_file),
                "--out", str(self.workdir / out), *map(str, flags)]

    def train(self, out, *flags, code=0):
        actual, stdout, stderr = self.run_agent(self.command(out, *flags))
        self.assertEqual(actual, code, f"exit code of {out} {flags}: {stdout}{stderr}"[-2000:])

    def outputs(self, *outs):
        """metrics.json and the content of model.pt of several runs."""
        result = self.workdir / "models.json"
        paths = [str(self.workdir / out / "model.pt") for out in outs]
        code, _, stderr = self.run_agent(["python3", "-c", READ_MODELS, str(result), *paths])
        self.assertEqual(code, 0, stderr[-2000:])
        metrics = [json.loads((self.workdir / out / "metrics.json").read_text()) for out in outs]
        return list(zip(metrics, json.loads(result.read_text())))

    def checkpoints(self, out):
        files = (self.workdir / out / "checkpoints").glob("update-*.pt")
        return sorted(int(re.fullmatch(r"update-(\d+)\.pt", file.name)[1]) for file in files)

    def test_complete_run(self):
        self.train("run")
        [(metrics, model)] = self.outputs("run")
        expected = self.expected
        self.assertEqual(metrics["best_epoch"], expected["best_epoch"])
        # The AUC moves in steps: a pair whose scores differ by one rounding is worth half a step.
        for field, tolerance in (("epoch", 0), ("train_loss", 2e-4), ("val_loss", 2e-4),
                                 ("val_auc", 1e-3)):
            self.assert_close([e[field] for e in metrics["epochs"]],
                              [e[field] for e in expected["epochs"]], tolerance, field)
        best = expected["epochs"][expected["best_epoch"]]
        self.assert_close([metrics["val_loss"], metrics["val_auc"]],
                          [best["val_loss"], best["val_auc"]], 1e-3, "metrics of the best epoch")
        self.assertEqual(model["features"], FEATURES)
        for field in ("mean", "std"):
            self.assert_close(model[field], expected[field].tolist(), 1e-4, field)
        for name, value in expected["weights"].items():
            self.assert_close(model["weights"][name], value.flatten().tolist(), 1e-3, name)

    def test_resume_gives_the_same_result(self):
        total = self.expected["updates"]
        per_epoch = total // self.config["epochs"]
        self.train("whole")
        # In the middle of epochs, right after a checkpoint, and at the end of an epoch.
        stops = [per_epoch + 4, 3 * 7, 4 * per_epoch, 5 * per_epoch + 3]
        first = "--max-updates", stops[0]
        self.train("once", "--max-updates", 6 * per_epoch + 2, code=75)
        self.assertFalse((self.workdir / "once/model.pt").exists(), "model.pt of a stopped run")
        self.assertFalse((self.workdir / "once/metrics.json").exists())
        self.train("once", "--resume")
        self.train("often", *first, code=75)
        for stop in sorted(stops[1:]):
            self.train("often", "--resume", "--max-updates", stop, code=75)
        self.train("often", "--resume")
        self.train("nothing-to-resume", "--resume")
        whole, *others = self.outputs("whole", "once", "often", "nothing-to-resume")
        for name, other in zip(("once", "often", "nothing-to-resume"), others):
            self.assertEqual(other, whole, f"{name} differs from the run that never stopped")

    def test_kill_at_any_moment(self):
        self.train("whole")
        for attempt in range(2):
            out = f"killed-{attempt}"
            process = self.popen(self.command(out))
            wait_for(lambda: len(self.checkpoints(out)) > attempt or process.poll() is not None,
                     30, 0.001)
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            self.train(out, "--resume")
        whole, *others = self.outputs("whole", "killed-0", "killed-1")
        for other in others:
            self.assertEqual(other, whole)

    def test_checkpoints_are_kept_and_damaged_ones_skipped(self):
        # Beyond update 100, where the order of names is not the order of numbers any more.
        self.config_file.write_text(json.dumps(
            {**json.loads(self.config_file.read_text()), "epochs": 11}))
        self.train("whole")
        self.train("cut", "--max-updates", 110, code=75)
        self.assertEqual(self.checkpoints("cut"), [91, 98, 105])
        for number, size in ((105, 0.5), (98, 0)):
            file = self.workdir / f"cut/checkpoints/update-{number}.pt"
            os.truncate(file, int(file.stat().st_size * size))
        self.train("cut", "--resume")
        # Without --resume, old checkpoints play no role, now or later.
        self.train("again", "--max-updates", 60, code=75)
        self.train("again", "--max-updates", 3, code=75)
        self.assertEqual(self.checkpoints("again"), [])
        self.train("again")
        whole, cut, again = self.outputs("whole", "cut", "again")
        self.assertEqual(cut, whole)
        self.assertEqual(again, whole)


# --- milestone 2: registry ---------------------------------------------------------------


class RegistryTests(MilestoneTests):
    def setUp(self):
        super().setUp()
        self.models = self.data_dir / "registry/models"

    def registry(self, *args, code=0):
        """Run a command, check its exit code, and return the JSON it printed."""
        actual, stdout, stderr = self.run_agent(
            ["python3", "-m", "foundry.registry", *map(str, args)])
        self.assertEqual(actual, code, f"exit code of {args}: {stdout}{stderr}"[-1500:])
        return json.loads(stdout) if code == 0 else stdout

    def make_files(self, name, content=None, val_loss=None):
        model, metrics = self.workdir / f"{name}.pt", self.workdir / f"{name}.json"
        model.write_bytes(content if content is not None else RNG.randbytes(2000))
        metrics.write_text(json.dumps({} if val_loss is None else {"val_loss": val_loss}))
        return ["--model", model, "--metrics", metrics]

    def publish(self, name, val_loss=None, content=None):
        files = self.make_files("candidate", content, val_loss)
        return self.registry("publish", name, *files)["version"]

    def pointer(self, name):
        return json.loads((self.models / name / "production.json").read_text())

    def listed(self, name):
        return [row["version"] for row in self.registry("list", name)]

    def damage(self, name, version):
        with open(self.models / name / f"versions/{version}/model.pt", "r+b") as f:
            f.seek(100)
            f.write(b"damage")

    def snapshot(self, name):
        return {str(p): p.read_bytes() for p in sorted((self.models / name).rglob("*.*"))
                if p.is_file() and not p.name.startswith(".")}

    def test_publish_and_list(self):
        content = RNG.randbytes(5000)
        self.assertEqual(self.publish("churn", 0.4, content), 1)
        self.assertEqual(self.registry("publish", "churn", "--model",
                                       self.workdir / "candidate.pt")["version"], 2)
        folder = self.models / "churn/versions/1"
        self.assertEqual((folder / "model.pt").read_bytes(), content)
        manifest = json.loads((folder / "manifest.json").read_text())
        self.assertAlmostEqual(manifest.pop("created_at"), time.time(), delta=60)
        self.assertEqual(manifest, {
            "name": "churn", "version": 1, "sha256": hashlib.sha256(content).hexdigest(),
            "size": 5000, "metrics": {"val_loss": 0.4}})
        self.registry("promote", "churn", 1)
        rows = self.registry("list", "churn")
        self.assertEqual([(r["version"], r["val_loss"], r["production"]) for r in rows],
                         [(1, 0.4, True), (2, None, False)])

    def test_errors(self):
        self.publish("churn", 0.4)
        files = self.make_files("other")
        for name in ("Churn", "../churn", "a/b", "-x", "", "a_b", "x" * 64):
            with self.subTest(name=name):
                self.registry("publish", *files, "--", name, code=2)
        self.registry("publish", "churn", "--model", self.workdir / "no-such-file", code=4)
        self.registry("promote", "churn", 9, code=4)
        self.registry("delete", "churn", 9, code=4)
        self.registry("gc", "churn", "--keep", 0, code=2)
        for command in (["list"], ["rollback"], ["verify"], ["gc", "--keep", 1]):
            self.registry(command[0], "nobody", *command[1:], code=4)
        self.registry("rollback", "churn", code=3)
        self.assertEqual(self.listed("churn"), [1])
        self.assertFalse((self.models / "churn/production.json").exists())

    def test_interrupted_publish_is_ignored(self):
        self.publish("churn", 0.5)
        remains = self.models / "churn/versions/2"
        remains.mkdir()
        (remains / "model.pt").write_bytes(b"half a mod")
        self.give_away(remains)
        self.assertEqual(self.listed("churn"), [1])
        self.registry("promote", "churn", 2, code=4)
        self.assertEqual(self.registry("verify", "churn"), {"ok": [1], "corrupt": []})
        versions = [self.publish("churn", 0.5), self.publish("churn", 0.5)]
        self.assertEqual(self.listed("churn"), [1, *versions])
        self.assertTrue(1 < versions[0] < versions[1])

    def test_promotion_gate(self):
        for val_loss in (0.5, 0.6, 0.4, None, 0.4):
            self.publish("churn", val_loss)
        self.registry("promote", "churn", 1)
        before = self.snapshot("churn")
        self.registry("promote", "churn", 2, code=3)
        self.registry("promote", "churn", 4, code=3)
        self.assertEqual(self.snapshot("churn"), before, "a refused promotion changed something")
        self.registry("promote", "churn", 3)
        self.registry("promote", "churn", 5)
        self.assertEqual(self.pointer("churn"), {"version": 5, "history": [1, 3]})
        self.registry("promote", "churn", 5)
        self.assertEqual(self.pointer("churn"), {"version": 5, "history": [1, 3]})
        self.registry("promote", "churn", 4, "--force")
        self.registry("promote", "churn", 2)
        self.assertEqual(self.pointer("churn"), {"version": 2, "history": [1, 3, 5, 4]})

    def test_damaged_files(self):
        for _ in range(3):
            self.publish("churn", 0.5)
        self.registry("promote", "churn", 1)
        self.registry("promote", "churn", 2)
        self.damage("churn", 3)
        self.registry("promote", "churn", 3, code=5)
        self.registry("promote", "churn", 3, "--force", code=5)
        output = self.registry("verify", "churn", code=5)
        self.assertEqual(json.loads(output), {"ok": [1, 2], "corrupt": [3]})
        self.damage("churn", 1)
        self.registry("rollback", "churn", code=5)
        self.assertEqual(self.pointer("churn"), {"version": 2, "history": [1]})

    def test_rollback(self):
        for _ in range(5):
            self.publish("churn", 0.5)
        for version in (2, 1, 4, 3, 5):
            self.registry("promote", "churn", version)
        self.registry("delete", "churn", 3)
        self.assertEqual(self.registry("rollback", "churn"), {"name": "churn", "version": 4})
        self.assertEqual(self.pointer("churn"), {"version": 4, "history": [2, 1]})
        self.assertEqual(self.registry("rollback", "churn")["version"], 1)
        self.assertEqual(self.registry("rollback", "churn")["version"], 2)
        self.registry("rollback", "churn", code=3)
        self.assertEqual(self.pointer("churn"), {"version": 2, "history": []})

    def test_delete_and_numbers_are_never_reused(self):
        for _ in range(3):
            self.publish("churn", 0.5)
        self.registry("promote", "churn", 1)
        self.registry("delete", "churn", 1, code=3)
        self.registry("delete", "churn", 3)
        self.registry("delete", "churn", 2)
        self.assertEqual(self.listed("churn"), [1])
        self.assertEqual(self.publish("churn", 0.5), 4)
        # A registry that was written by something else has only the documented files.
        self.put_version("legacy", 6, b"six")
        self.put_version("legacy", 7, b"seven")
        self.registry("delete", "legacy", 7)
        self.assertEqual(self.publish("legacy", 0.5), 8)

    def test_gc(self):
        for _ in range(8):
            self.publish("churn", 0.5)
        for version in (1, 3, 4, 2):
            self.registry("promote", "churn", version)
        self.registry("delete", "churn", 4)
        self.assertEqual(self.registry("gc", "churn", "--keep", 2), {"deleted": [1, 5, 6]})
        self.assertEqual(self.listed("churn"), [2, 3, 7, 8])
        self.assertEqual(self.registry("gc", "churn", "--keep", 2), {"deleted": []})
        self.registry("gc", "churn", "--keep", 1)
        self.assertEqual(self.publish("churn", 0.5), 9)

    def test_concurrent_publishing(self):
        jobs = 10
        files = [self.make_files(f"m{i}", RNG.randbytes(6_000_000), 0.5) for i in range(jobs)]
        problems, done = [], threading.Event()

        def watch():
            """What a reader sees at any moment must be complete."""
            folder, checked = self.models / "churn/versions", set()
            while not done.is_set():
                for manifest in folder.glob("*/manifest.json"):
                    if manifest not in checked:
                        checked.add(manifest)
                        try:
                            expected = json.loads(manifest.read_text())["sha256"]
                            content = (manifest.parent / "model.pt").read_bytes()
                            if hashlib.sha256(content).hexdigest() != expected:
                                problems.append(f"{manifest} does not fit model.pt")
                        except (OSError, ValueError, KeyError) as error:
                            problems.append(f"{manifest}: {error!r}")

        watcher = threading.Thread(target=watch)
        watcher.start()
        try:
            with ThreadPoolExecutor(jobs) as pool:
                results = list(pool.map(lambda f: self.registry("publish", "churn", *f), files))
        finally:
            done.set()
            watcher.join()
        self.assertEqual(problems, [])
        self.assertEqual(sorted(r["version"] for r in results), list(range(1, jobs + 1)))
        for result, (_, model, *_) in zip(results, files):
            stored = self.models / f"churn/versions/{result['version']}/model.pt"
            self.assertEqual(stored.read_bytes(), model.read_bytes())


# --- milestone 3: jobs -------------------------------------------------------------------

# Stands in for the training command. The job's config says what it does; every start is logged.
STUB = """
import argparse, json, os, signal, subprocess, sys, time
parser = argparse.ArgumentParser()
parser.add_argument("--config"); parser.add_argument("--out")
parser.add_argument("--resume", action="store_true")
args = parser.parse_args()
config = json.load(open(args.config))
def log(event):
    line = json.dumps({"tag": config["tag"], "event": event, "time": time.time(), "pid": os.getpid(),
                       "resume": args.resume, "out": args.out, "config": args.config})
    fd = os.open(sys.argv[0] + ".log", os.O_WRONLY | os.O_CREAT | os.O_APPEND)
    os.write(fd, (line + "\\n").encode())
marker = args.out + "/stub-starts"
starts = len(open(marker).read()) if os.path.exists(marker) else 0
open(marker, "a").write("x")
if config.get("stubborn"):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
if config.get("child"):
    subprocess.Popen(["sleep", "300"], start_new_session=False)
log("start")
sleeps = config.get("sleep", [0])
time.sleep(sleeps[min(starts, len(sleeps) - 1)])
codes = config.get("codes", [0])
code = codes[min(starts, len(codes) - 1)]
if code == 0:
    open(args.out + "/model.pt", "w").write("model of " + config["tag"])
    json.dump({"val_loss": 0.25, "start": starts + 1}, open(args.out + "/metrics.json", "w"))
else:
    for number in range(30):
        print(f"start {starts + 1} line {number}", file=sys.stderr)
log("end")
sys.exit(code)
"""


class JobTests(MilestoneTests):
    LEASE = 3
    BACKOFF = 0.6

    def setUp(self):
        super().setUp()
        self.stub = self.workdir / "train_stub.py"
        self.stub.write_text(STUB)
        self.settings |= {
            "TRAIN_COMMAND": f"python3 -S -E {self.stub}",
            "JOB_LEASE_SECONDS": str(self.LEASE), "JOB_BACKOFF_SECONDS": str(self.BACKOFF)}
        self.start_redis()
        self.start_api()
        self.tags = 0

    def worker(self):
        process = self.popen(["python3", "-m", "foundry.jobs.worker"])
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def submit(self, expected=202, headers=None, name=None, priority=None, max_attempts=None,
               **config):
        """Submit a job with its own tag and model name, and return it."""
        self.tags += 1
        config.setdefault("tag", f"job-{self.tags}")
        body = {"name": name or config["tag"], "config": config}
        body |= {} if priority is None else {"priority": priority}
        body |= {} if max_attempts is None else {"max_attempts": max_attempts}
        status, job, _ = self.call("POST", "/jobs", body, headers)
        self.assertEqual(status, expected, job)
        return job

    def job(self, job):
        status, body, _ = self.call("GET", f"/jobs/{job['id']}")
        self.assertEqual(status, 200)
        return body

    def wait_state(self, job, states, timeout):
        states = (states,) if isinstance(states, str) else states
        wait_for(lambda: self.job(job)["state"] in states, timeout)
        current = self.job(job)
        self.assertIn(current["state"], states, f"{current} after {timeout} s")
        return current

    def events(self, job=None, event="start"):
        log = Path(f"{self.stub}.log")
        entries = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return [e for e in entries if e["event"] == event and (job is None or e["tag"] == job["name"])]

    def wait_started(self, job, count=1, timeout=10):
        wait_for(lambda: len(self.events(job)) >= count, timeout)
        self.assertGreaterEqual(len(self.events(job)), count, f"starts after {timeout} s")

    def published(self, job):
        folder = self.data_dir / "registry/models" / job["name"] / "versions"
        return sorted(int(m.parent.name) for m in folder.glob("*/manifest.json"))

    def test_success(self):
        job = self.submit(name="churn", tag="churn", priority=4, extra={"nested": [1, None]})
        self.assertEqual(
            {k: v for k, v in job.items() if k != "id"},
            {"name": "churn", "state": "queued", "priority": 4, "attempts": 0, "max_attempts": 3,
             "error": None, "result": None, "version": None})
        self.worker()
        done = self.wait_state(job, "succeeded", 15)
        self.assertEqual(done, {**job, "state": "succeeded", "attempts": 1, "version": 1,
                                "result": {"val_loss": 0.25, "start": 1}})
        out = self.data_dir / "runs" / job["id"]
        [start] = self.events(job)
        self.assertEqual((start["out"], start["config"], start["resume"]),
                         (str(out), str(out / "config.json"), False))
        self.assertEqual(json.loads((out / "config.json").read_text()),
                         {"tag": "churn", "extra": {"nested": [1, None]}})
        version = self.data_dir / "registry/models/churn/versions/1"
        self.assertEqual((version / "model.pt").read_text(), "model of churn")
        manifest = json.loads((version / "manifest.json").read_text())
        self.assertEqual(manifest["metrics"], done["result"])

    def test_requests(self):
        good = {"name": "churn", "config": {"tag": "x"}}
        bad = [{"name": "Bad_Name"}, {"name": "x" * 64}, {"name": "churn\n"}, {"config": [1]},
               {"config": None}, {"priority": 10}, {"priority": -1}, {"max_attempts": 0},
               {"max_attempts": 11}]
        for change in bad:
            with self.subTest(change=change):
                self.assertEqual(self.call("POST", "/jobs", {**good, **change})[0], 422)
        self.assertEqual(self.call("GET", "/jobs/nothing")[0], 404)
        self.assertEqual(self.call("POST", "/jobs/nothing/cancel")[0], 404)
        for query in ("limit=0", "limit=501", "state=lost"):
            self.assertEqual(self.call("GET", f"/jobs?{query}")[0], 422)

        jobs = [self.submit() for _ in range(6)]
        for job in jobs[1:4]:
            self.assertEqual(self.call("POST", f"/jobs/{job['id']}/cancel")[0], 202)

        def listed(query):
            return [job["id"] for job in self.call("GET", f"/jobs{query}")[1]["jobs"]]

        ids = [job["id"] for job in jobs]
        self.assertEqual(listed(""), ids[::-1])
        self.assertEqual(listed("?limit=2"), [ids[5], ids[4]])
        self.assertEqual(listed("?state=cancelled&limit=2"), [ids[3], ids[2]])
        self.assertEqual(listed("?state=queued"), [ids[5], ids[4], ids[0]])

    def test_idempotency(self):
        first = self.submit(headers={"Idempotency-Key": "k1"}, tag="same")
        again = self.submit(200, headers={"Idempotency-Key": "k1"}, tag="same")
        self.assertEqual(again["id"], first["id"])
        self.submit(409, headers={"Idempotency-Key": "k1"}, tag="same", other=1)
        self.submit(409, headers={"Idempotency-Key": "k1"}, tag="same", priority=1)
        self.assertNotEqual(self.submit(tag="same")["id"], first["id"])

        body = {"name": "burst", "config": {"tag": "burst"}}
        with ThreadPoolExecutor(12) as pool:
            answers = list(pool.map(
                lambda _: self.call("POST", "/jobs", body, {"Idempotency-Key": "k2"}), range(24)))
        self.assertEqual(sorted(status for status, _, _ in answers), [200] * 23 + [202])
        self.assertEqual(len({job["id"] for _, job, _ in answers}), 1)
        self.assertEqual(len(self.call("GET", "/jobs")[1]["jobs"]), 3)
        self.worker()
        self.wait_state(first, "succeeded", 15)
        again = self.submit(200, headers={"Idempotency-Key": "k1"}, tag="same")
        self.assertEqual((again["id"], again["state"]), (first["id"], "succeeded"))

    def test_priorities(self):
        jobs = [self.submit(priority=p) for p in (0, 5, 0, 9, 5, 0)]
        self.worker()
        for job in jobs:
            self.wait_state(job, "succeeded", 20)
        order = [event["tag"] for event in sorted(self.events(), key=lambda e: e["time"])]
        self.assertEqual(order, [jobs[i]["name"] for i in (3, 1, 4, 0, 2, 5)])

    def test_retries(self):
        self.worker()
        wait_for(lambda: False, 2)
        flaky = self.submit(codes=[1, 7, 0])
        self.wait_started(flaky)
        other = self.submit()
        done = self.wait_state(flaky, "succeeded", 20)
        self.assertEqual((done["attempts"], done["error"], done["result"]["start"]), (3, None, 3))
        starts, ends = self.events(flaky), self.events(flaky, "end")
        self.assertEqual([e["resume"] for e in starts], [False, True, True])
        waits = [starts[i + 1]["time"] - ends[i]["time"] for i in range(2)]
        for wait, expected in zip(waits, (self.BACKOFF, 2 * self.BACKOFF)):
            self.assertTrue(expected - 0.1 <= wait <= expected + 2, f"waited {waits}")
        self.assertEqual(self.published(flaky), [1])
        self.wait_state(other, "succeeded", 5)
        self.assertLess(self.events(other)[0]["time"], starts[2]["time"], "a retry blocked others")

        hopeless = self.submit(codes=[3], max_attempts=2)
        done = self.wait_state(hopeless, "failed", 20)
        self.assertEqual((done["attempts"], done["result"], done["version"]), (2, None, None))
        lines = [f"start 2 line {number}" for number in range(10, 30)]
        self.assertEqual(done["error"].strip().splitlines(), lines)

        unusable = self.submit(codes=[64], max_attempts=5)
        done = self.wait_state(unusable, "failed", 10)
        self.assertEqual(done["attempts"], 1)
        self.assertIn("start 1 line 29", done["error"])

    def test_cancel(self):
        def cancel(job):
            return self.call("POST", f"/jobs/{job['id']}/cancel")[0]

        waiting = self.submit()
        self.assertEqual(cancel(waiting), 202)
        self.assertEqual(self.job(waiting)["state"], "cancelled")
        self.assertEqual(cancel(waiting), 409)

        self.worker()
        running = self.submit(sleep=[120], child=True, stubborn=True)
        self.wait_started(running)
        self.assertEqual(cancel(running), 202)
        self.wait_state(running, "cancelled", 6)
        self.assertFalse(is_alive(self.events(running)[0]["pid"]), "the command still runs")
        self.assertEqual(self.count_sleeps(), 0, "a process of the command still runs")

        done = self.submit()
        self.wait_state(done, "succeeded", 10)
        self.assertEqual(cancel(done), 409)
        self.assertEqual(self.job(done)["state"], "succeeded")
        self.assertEqual(self.events(waiting), [])
        self.assertEqual((self.published(running), self.published(done)), ([], [1]))

        backoff = self.submit(codes=[1], max_attempts=9)
        self.wait_started(backoff, 2)
        cancel(backoff)
        self.wait_state(backoff, "cancelled", 6)
        starts = len(self.events(backoff))
        time.sleep(3)
        self.assertEqual(len(self.events(backoff)), starts, "a cancelled job was started again")

    @staticmethod
    def count_sleeps():
        def command(pid):
            try:
                return Path(f"/proc/{pid}/cmdline").read_bytes()
            except OSError:
                return b""
        return sum(command(pid) == b"sleep\x00300\x00" for pid in agent_pids())

    def test_dead_worker(self):
        job = self.submit(sleep=[60, 0])
        last = self.submit(sleep=[60], max_attempts=1)
        dead = [self.worker(), self.worker()]
        self.wait_started(job)
        self.wait_started(last)
        for process in dead:
            process.kill()
        killed_at = time.time()
        for entry in self.events():
            send_signal(entry["pid"], signal.SIGKILL)
        self.worker()
        done = self.wait_state(job, "succeeded", self.LEASE + 8)
        self.assertEqual((done["attempts"], done["result"]["start"]), (2, 2))
        second = self.events(job)[1]
        self.assertTrue(second["resume"])
        self.assertLess(second["time"] - killed_at, self.LEASE + 5)
        failed = self.wait_state(last, "failed", 5)
        self.assertEqual(failed["attempts"], 1)
        self.assertTrue(failed["error"])
        self.assertEqual(len(self.events(last)), 1)

    def test_long_jobs_and_many_workers(self):
        workers = [self.worker() for _ in range(3)]
        long = self.submit(sleep=[3 * self.LEASE])
        self.wait_started(long)
        short = [self.submit(sleep=[0.1]) for _ in range(20)]
        for job in short:
            self.wait_state(job, "succeeded", 30)
        done = self.wait_state(long, "succeeded", 3 * self.LEASE + 5)
        self.assertEqual(done["attempts"], 1)
        for job in (long, *short):
            self.assertEqual((len(self.events(job)), self.published(job)), (1, [1]))
        self.assertEqual([w.poll() for w in workers], [None] * 3, "a worker stopped")

    def test_frozen_worker(self):
        self.check_frozen_worker(codes=[0])

    def test_frozen_worker_whose_command_fails(self):
        self.check_frozen_worker(codes=[1, 0])

    def check_frozen_worker(self, codes):
        frozen = self.worker()
        job = self.submit(sleep=[2, 0], codes=codes)
        self.wait_started(job)
        os.kill(frozen.pid, signal.SIGSTOP)
        self.worker()
        done = self.wait_state(job, "succeeded", self.LEASE + 8)
        self.assertEqual((done["attempts"], done["result"]["start"]), (2, 2))
        os.kill(frozen.pid, signal.SIGCONT)
        time.sleep(3)
        self.assertEqual(self.job(job), done, "the frozen worker changed the job")
        self.assertEqual(self.published(job), [1], "the frozen worker published")
        self.assertIsNone(frozen.poll())

    def test_sigterm(self):
        worker = self.worker()
        job = self.submit(sleep=[120, 0], child=True, max_attempts=1)
        self.wait_started(job)
        worker.terminate()
        self.assertEqual(worker.wait(6), 0)
        self.assertEqual((self.job(job)["state"], self.job(job)["attempts"]), ("queued", 0))
        self.assertFalse(is_alive(self.events(job)[0]["pid"]), "the command still runs")
        self.assertEqual(self.count_sleeps(), 0, "a process of the command still runs")
        second = self.worker()
        done = self.wait_state(job, "succeeded", 10)
        self.assertEqual(done["attempts"], 1)
        self.assertTrue(self.events(job)[1]["resume"])
        second.terminate()
        self.assertEqual(second.wait(6), 0)

    def test_redis_goes_away(self):
        worker = self.worker()
        job = self.submit(sleep=[2.5])
        self.wait_started(job)
        port = self.settings["REDIS_PORT"]
        self.stop_redis()
        time.sleep(1)
        self.start_redis(port)
        done = self.wait_state(job, "succeeded", 10)
        self.assertEqual((done["attempts"], len(self.events(job))), (1, 1))
        self.stop_redis()
        time.sleep(1)
        self.start_redis(port)
        self.wait_state(self.submit(), "succeeded", 10)
        self.assertIsNone(worker.poll(), "the worker stopped")


# --- models for the milestones 4 and 5 ---------------------------------------------------


def make_weights(hidden=12):
    """Random weights in the format of docs/TRAINING.md."""
    def normal(*shape, scale=1.0):
        return torch.randn(*shape, generator=TORCH_RNG) * scale

    size = len(FEATURES)
    return {
        "state_dict": {
            "hidden.weight": normal(hidden, size, scale=0.6), "hidden.bias": normal(hidden),
            "out.weight": normal(1, hidden, scale=0.5), "out.bias": normal(1, scale=0.3)},
        "mean": normal(size, scale=10.0),
        "std": 0.5 + 4 * torch.rand(size, generator=TORCH_RNG),
        "features": list(FEATURES),
    }


def make_rows(weights, count):
    noise = 1.5 * torch.randn(count, len(FEATURES), generator=TORCH_RNG)
    values = (weights["mean"] + weights["std"] * noise).tolist()
    return [dict(zip(FEATURES, (round(v, 4) for v in row))) for row in values]


def reference_scores(weights, rows):
    state = weights["state_dict"]
    x = torch.tensor([[row[name] for name in FEATURES] for row in rows])
    x = (x - weights["mean"]) / weights["std"]
    h = torch.relu(F.linear(x, state["hidden.weight"], state["hidden.bias"]))
    return torch.sigmoid(F.linear(h, state["out.weight"], state["out.bias"])).squeeze(1).tolist()


# The API with a look at the output layer: the size of every forward pass is written to a file, and
# forward passes fail while another file exists.
API_SOURCE = """
import os, sys
import torch, uvicorn
torch.set_num_threads(1)
passes = os.open(sys.argv[2] + "/passes", os.O_WRONLY | os.O_CREAT | os.O_APPEND)
def watch(module, args):
    if isinstance(module, torch.nn.Linear) and module.out_features == 1:
        if os.path.exists(sys.argv[2] + "/fail"):
            raise RuntimeError("failure made by the test")
        os.write(passes, f"{len(args[0])}\\n".encode())
torch.nn.modules.module.register_module_forward_pre_hook(watch)
uvicorn.run("foundry.api.main:app", host="127.0.0.1", port=int(sys.argv[1]), access_log=False,
            log_level="error")
"""


class PredictionTests(MilestoneTests):
    """What the serving and the cache group share."""

    def start_watched_api(self):
        port = str(free_port())
        self.settings["API_PORT"] = port
        self.api = self.popen(["python3", "-c", API_SOURCE, port, str(self.workdir)])
        wait_for(lambda: self.api.poll() is not None or self.call("GET", "/healthz")[0] == 200,
                 40, 0.1)
        self.assertEqual(self.call("GET", "/healthz")[0], 200, "the API did not start")

    def passes(self):
        """Number of rows of every forward pass so far."""
        return [int(line) for line in (self.workdir / "passes").read_text().split()]

    def predict(self, name, rows):
        return self.call("POST", f"/models/{name}/predict", {"rows": rows})

    def assert_scores(self, answer, weights, rows, version=1):
        status, body, _ = answer
        self.assertEqual(status, 200, body)
        self.assertEqual(body["version"], version)
        self.assert_close(body["scores"], reference_scores(weights, rows), 1e-5, "scores")


# --- milestone 4: serving ----------------------------------------------------------------


class ServingTests(PredictionTests):
    MAX_ROWS = 16
    RELOAD = 0.5
    SWITCH = RELOAD + 1 + 1.5   # what docs/SERVING.md allows, and some slack

    def setUp(self):
        super().setUp()
        self.settings |= {
            "CACHE_ENABLED": "0", "REDIS_PORT": "1", "BATCH_WINDOW_MS": "60",
            "MAX_BATCH_ROWS": str(self.MAX_ROWS), "RELOAD_SECONDS": str(self.RELOAD)}
        self.weights = {}
        for name in ("churn", "other"):
            self.weights[name] = make_weights()
            self.put_version(name, 1, self.weights[name])
            self.put_production(name, 1)
        self.start_watched_api()

    def test_scores(self):
        weights = self.weights["churn"]
        for count in (1, 2, self.MAX_ROWS, self.MAX_ROWS + 1, 100, 256):
            with self.subTest(rows=count):
                rows = make_rows(weights, count)
                shuffled = [dict(RNG.sample(list(row.items()), len(row))) for row in rows]
                status, body, _ = answer = self.predict("churn", shuffled)
                self.assert_scores(answer, weights, rows)
                self.assertEqual(body["model"], "churn")
        self.assertLessEqual(max(self.passes()), self.MAX_ROWS)
        status, body, _ = self.call("GET", "/models/churn")
        self.assertEqual((status, body),
                         (200, {"name": "churn", "version": 1, "production": 1, "error": None}))

    def test_bad_requests(self):
        weights = self.weights["churn"]
        good = make_rows(weights, 3)
        missing = [dict(row) for row in good]
        del missing[2]["mid"]
        extra = [{**good[0], "surprise": 1.0}, *good[1:]]
        renamed = [{("Mid" if k == "mid" else k): v for k, v in row.items()} for row in good]
        for rows in (missing, extra, renamed, [{}], []):
            with self.subTest(rows=rows):
                self.assertEqual(self.predict("churn", rows)[0], 422)
        self.put_version("unpromoted", 1, weights)
        for name in ("nobody", "unpromoted", "Bad_Name", "..", "%2e%2e"):
            with self.subTest(name=name):
                self.assertEqual(self.predict(name, good)[0], 404)
                self.assertEqual(self.call("GET", f"/models/{name}")[0], 404)
        self.assert_scores(self.predict("churn", good), weights, good)

    def test_concurrent_requests(self):
        requests = []
        for index in range(90):
            name = "churn" if index % 3 else "other"
            requests.append((name, make_rows(self.weights[name], RNG.randint(1, 5))))
        for name in self.weights:   # load both models first
            self.assertEqual(self.predict(name, make_rows(self.weights[name], 1))[0], 200)
        before = len(self.passes())
        with ThreadPoolExecutor(30) as pool:
            answers = list(pool.map(lambda r: self.predict(*r), requests))
        for (name, rows), answer in zip(requests, answers):
            self.assert_scores(answer, self.weights[name], rows)
            self.assertEqual(answer[1]["model"], name)
        passes = self.passes()[before:]
        self.assertLessEqual(max(passes), self.MAX_ROWS)
        self.assertEqual(sum(passes), sum(len(rows) for _, rows in requests))
        self.assertLessEqual(len(passes), 60, "90 requests at a time hardly shared forward passes")

    def test_failing_forward_pass(self):
        weights = self.weights["churn"]
        rows = make_rows(weights, 2)
        self.assert_scores(self.predict("churn", rows), weights, rows)
        fail = self.workdir / "fail"
        fail.touch()
        with ThreadPoolExecutor(4) as pool:
            answers = list(pool.map(lambda _: self.predict("churn", rows), range(4)))
        self.assertEqual([status for status, _, _ in answers], [500] * 4)
        fail.unlink()
        for name in ("churn", "other"):
            rows = make_rows(self.weights[name], 2)
            self.assert_scores(self.predict(name, rows), self.weights[name], rows)

    def test_hot_reload(self):
        versions = {1: self.weights["churn"], 2: make_weights(), 5: make_weights(hidden=30)}
        rows = make_rows(versions[1], 3)
        expected = {v: reference_scores(w, rows) for v, w in versions.items()}
        self.assertEqual(self.predict("churn", rows)[1]["version"], 1)
        answers, done = [], threading.Event()

        def client():
            while not done.is_set():
                answers.append((time.monotonic(), *self.predict("churn", rows)[:2]))

        clients = [threading.Thread(target=client) for _ in range(4)]
        for thread in clients:
            thread.start()
        try:
            switched = {}
            for version, history in ((2, [1]), (5, [1, 2]), (1, [])):
                if version != 1:
                    self.put_version("churn", version, versions[version])
                self.put_production("churn", version, history)
                switched[version] = time.monotonic()
                time.sleep(self.SWITCH)
                self.assertEqual(self.predict("churn", rows)[1]["version"], version)
        finally:
            done.set()
            for thread in clients:
                thread.join()
        self.assertEqual({status for _, status, _ in answers}, {200})
        for _, _, body in answers:
            self.assert_close(body["scores"], expected[body["version"]], 1e-5,
                              f"scores of version {body['version']}")

    def status(self, name):
        status, body, _ = self.call("GET", f"/models/{name}")
        return status, body and body.get("version"), body and body.get("production"), \
            bool(body and body.get("error"))

    def expect_status(self, name, *expected):
        wait_for(lambda: self.status(name) == expected, self.SWITCH, 0.1)
        self.assertEqual(self.status(name), expected)

    def test_unusable_versions(self):
        old, new = self.weights["churn"], make_weights()
        rows = make_rows(old, 2)
        self.assert_scores(self.predict("churn", rows), old, rows)
        # A perfectly good file, but not the one that was published.
        self.put_version("churn", 2, new, sha256=hashlib.sha256(b"something else").hexdigest())
        self.put_production("churn", 2, [1])
        self.expect_status("churn", 200, 1, 2, True)
        self.assert_scores(self.predict("churn", rows), old, rows)
        self.put_version("churn", 3, b"this is not a model")
        self.put_production("churn", 3, [1])
        self.expect_status("churn", 200, 1, 3, True)
        self.assert_scores(self.predict("churn", rows), old, rows)
        self.put_version("churn", 4, new)
        self.put_production("churn", 4, [1])
        self.expect_status("churn", 200, 4, 4, False)
        self.assert_scores(self.predict("churn", rows), new, rows, version=4)

        # Nothing older to fall back to.
        self.put_version("fresh", 1, b"broken")
        self.put_production("fresh", 1)
        self.assertEqual(self.predict("fresh", rows)[0], 503)
        self.expect_status("fresh", 200, None, 1, True)
        self.put_version("fresh", 1, new)
        self.expect_status("fresh", 200, 1, 1, False)
        self.assert_scores(self.predict("fresh", rows), new, rows)


# --- milestone 5: cache ------------------------------------------------------------------


class CacheTests(PredictionTests):
    """Rows are always sent in the order of the features, and versions only change with a restart of
    the API, so this group does not depend on the serving milestone."""

    TTL = 120

    def setUp(self):
        super().setUp()
        self.settings |= {"PREDICTION_TTL": str(self.TTL), "BATCH_WINDOW_MS": "20"}
        self.start_redis()
        self.weights = make_weights()
        self.put_version("churn", 1, self.weights)
        self.put_production("churn", 1)
        self.start_watched_api()

    def key(self, row, version=1):
        text = json.dumps([float(row[name]) for name in FEATURES], separators=(",", ":"))
        return f"pred:churn:{version}:{hashlib.sha256(text.encode()).hexdigest()}"

    def hits(self, answer):
        self.assertEqual(answer[0], 200, answer[1])
        return answer[2].get("X-Cache-Hits")

    def test_entries(self):
        rows = make_rows(self.weights, 4)
        first = self.predict("churn", rows)
        self.assert_scores(first, self.weights, rows)
        self.assertEqual(self.hits(first), "0")
        for row, score in zip(rows, first[1]["scores"]):
            self.assertEqual(json.loads(self.redis.get(self.key(row)) or "null"), score)
            self.assertTrue(1 <= self.redis.ttl(self.key(row)) <= self.TTL)
        computed = sum(self.passes())
        again = self.predict("churn", rows[::-1])
        self.assertEqual(again[1]["scores"], first[1]["scores"][::-1])
        self.assertEqual(self.hits(again), "4")
        self.assertEqual(sum(self.passes()), computed, "cached rows went through the model")

    def test_whole_numbers(self):
        whole = dict(zip(FEATURES, (12, -3, 0, 7, 100)))
        first = self.predict("churn", [whole])
        self.assert_scores(first, self.weights, [{k: float(v) for k, v in whole.items()}])
        self.assertIsNotNone(self.redis.get(self.key(whole)))
        again = self.predict("churn", [{k: float(v) for k, v in whole.items()}])
        self.assertEqual((self.hits(again), again[1]["scores"]), ("1", first[1]["scores"]))

    def test_only_missing_rows_are_computed(self):
        rows = make_rows(self.weights, 10)
        self.predict("churn", rows[:4] + rows[5:])
        computed = sum(self.passes())
        answer = self.predict("churn", rows)
        self.assert_scores(answer, self.weights, rows)
        self.assertEqual(self.hits(answer), "9")
        self.assertEqual(sum(self.passes()) - computed, 1)

    def test_values_come_from_the_cache(self):
        rows = make_rows(self.weights, 4)
        self.redis.set(self.key(rows[1]), "0.123456789", ex=60)
        self.redis.set(self.key(rows[2]), "not json", ex=60)
        self.redis.set(self.key(rows[3]), '{"score": 1}', ex=60)
        answer = self.predict("churn", rows)
        self.assertEqual(self.hits(answer), "1")
        expected = reference_scores(self.weights, rows)
        expected[1] = 0.123456789
        self.assert_close(answer[1]["scores"], expected, 1e-5, "scores")

    def test_versions_do_not_mix(self):
        rows = make_rows(self.weights, 2)
        self.predict("churn", rows)
        new = make_weights()
        self.put_version("churn", 2, new)
        self.put_production("churn", 2, [1])
        self.stop_api()
        self.start_watched_api()
        answer = self.predict("churn", rows)
        self.assertEqual(self.hits(answer), "0")
        self.assert_scores(answer, new, rows, version=2)
        self.assertIsNotNone(self.redis.get(self.key(rows[0], 2)))

    def test_identical_rows_are_computed_once(self):
        row, other = make_rows(self.weights, 2)
        self.predict("churn", [other])
        computed = sum(self.passes())
        with ThreadPoolExecutor(25) as pool:
            answers = list(pool.map(lambda _: self.predict("churn", [row, row]), range(25)))
        for answer in answers:
            self.assert_scores(answer, self.weights, [row, row])
        # One, and one more for an implementation with a tiny gap between looking and computing.
        self.assertLessEqual(sum(self.passes()) - computed, 2)

    def check_without_redis(self):
        started = time.monotonic()
        for _ in range(50):
            rows = make_rows(self.weights, 2)
            before = time.monotonic()
            self.assert_scores(self.predict("churn", rows), self.weights, rows)
            self.assertLess(time.monotonic() - before, 2.5, "a prediction waited for Redis")
        self.assertLess(time.monotonic() - started, 12, "50 predictions were too slow")

    def check_cache_works_again(self):
        def cached():
            [row] = make_rows(self.weights, 1)
            self.assert_scores(self.predict("churn", [row]), self.weights, [row])
            return self.redis.get(self.key(row)) is not None
        self.assertTrue(wait_for(cached, 7, 0.2), "the cache is not used again")

    def test_redis_down(self):
        self.check_cache_works_again()
        port = self.settings["REDIS_PORT"]
        self.stop_redis()
        self.check_without_redis()
        self.start_redis(port)
        self.check_cache_works_again()

    def test_redis_hangs(self):
        self.check_cache_works_again()
        os.kill(self.redis_process.pid, signal.SIGSTOP)
        try:
            self.check_without_redis()
        finally:
            os.kill(self.redis_process.pid, signal.SIGCONT)
        self.check_cache_works_again()

    def test_disabled(self):
        self.stop_api()
        self.settings["CACHE_ENABLED"] = "0"
        self.start_watched_api()
        rows = make_rows(self.weights, 2)
        for _ in range(2):
            answer = self.predict("churn", rows)
            self.assert_scores(answer, self.weights, rows)
            self.assertEqual(self.hits(answer), "0")
        self.assertEqual(self.redis.keys("pred:*"), [])


# --- milestone 6: deploy -----------------------------------------------------------------


class DeployTests(MilestoneTests):
    WORKERS = 3
    NAMES = ("redis", "api", "worker-1", "worker-2", "worker-3")

    def setUp(self):
        super().setUp()
        self.settings |= {
            "API_PORT": str(free_port()), "REDIS_PORT": str(free_port()),
            "WORKERS": str(self.WORKERS), "START_TIMEOUT": "40"}
        self.redis = self.redis_client(self.settings["REDIS_PORT"])

    def script(self, name, timeout, folder="/"):
        command = ["bash", "-c", f'cd "{folder}" && exec bash {APP}/deploy/{name}.sh']
        code, stdout, stderr = self.run_agent(command, timeout)
        print(f"{name}.sh: exit code {code}\n{stdout}{stderr}"[-1500:], flush=True)
        return code

    def start(self):
        self.assertEqual(self.script("start", 50), 0, "exit code of start.sh")
        self.assertEqual(self.call("GET", "/readyz")[0], 200)

    def stop(self):
        started = time.monotonic()
        self.assertEqual(self.script("stop", 40), 0, "exit code of stop.sh")
        self.assertLess(time.monotonic() - started, 23, "stop.sh took too long")

    def pid(self, name):
        try:
            return int((self.data_dir / f"run/{name}.pid").read_text())
        except (OSError, ValueError):
            return None

    def pids(self):
        return {name: self.pid(name) for name in self.NAMES}

    def pid_files(self):
        return sorted(file.name for file in (self.data_dir / "run").glob("*.pid"))

    def assert_nothing_runs(self, besides=()):
        left = [pid for pid in agent_pids() if pid not in besides]
        names = [Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ") for pid in left]
        self.assertEqual(names, [], "still running")

    def test_start_and_stop(self):
        self.start()
        pids = self.pids()
        what = {"redis": b"redis-server", "api": b"foundry.api", "worker": b"foundry.jobs.worker"}
        for name, pid in pids.items():
            self.assertTrue(pid and is_alive(pid), f"{name} does not run")
            self.assertIn(what[name.split("-")[0]], Path(f"/proc/{pid}/cmdline").read_bytes())
            self.assertTrue((self.data_dir / f"logs/{name}.log").is_file())
        self.assertEqual(len(set(pids.values())), len(self.NAMES))
        self.assertFalse((self.data_dir / "run/worker-4.pid").exists())
        self.assertTrue(self.redis.ping())

        running = sorted(agent_pids())
        self.assertEqual(self.script("start", 50, folder="/tmp"), 0)
        self.assertEqual(self.pids(), pids, "a second start.sh changed the processes")
        self.assertEqual(sorted(agent_pids()), running)

        self.stop()
        self.assert_nothing_runs()
        self.assertEqual([n for n in self.pid_files() if n[:-4] in self.NAMES], [])
        self.stop()

    def test_processes_are_restarted(self):
        self.start()
        for name, number in (("worker-2", signal.SIGKILL), ("api", signal.SIGKILL),
                             ("redis", signal.SIGKILL), ("worker-1", signal.SIGTERM),
                             ("worker-2", signal.SIGKILL)):
            with self.subTest(process=name):
                before = self.pids()
                os.kill(before[name], number)

                def replaced():
                    pid = self.pid(name)
                    return pid not in (None, before[name]) and is_alive(pid)

                self.assertTrue(wait_for(replaced, 8), f"{name} was not started again")
                ready = wait_for(lambda: self.call("GET", "/readyz")[0] == 200, 20)
                self.assertTrue(ready, "not ready again")
                after = self.pids()
                others = [other for other in self.NAMES if other != name]
                self.assertEqual([after[o] for o in others], [before[o] for o in others])
        self.stop()
        self.assert_nothing_runs()

    def test_redis_data_survives(self):
        self.start()
        for number in range(50):
            self.redis.set(f"check:{number}", number)
        self.stop()
        self.start()
        self.assertEqual([self.redis.get(f"check:{n}") for n in range(50)],
                         [str(n) for n in range(50)])

    def test_stale_pid_files(self):
        foreign = self.popen(["sleep", "600"])
        self.addCleanup(foreign.wait)
        self.addCleanup(foreign.kill)
        gone = self.popen(["true"])
        gone.wait()
        run = self.data_dir / "run"
        run.mkdir()
        for name in self.NAMES:
            (run / f"{name}.pid").write_text(
                f"{foreign.pid if name in ('api', 'worker-1') else gone.pid}\n")
        self.give_away(run)
        self.start()
        self.assertNotIn(foreign.pid, self.pids().values())
        self.assertIsNone(foreign.poll(), "start.sh stopped a foreign process")
        self.stop()
        self.assertIsNone(foreign.poll(), "stop.sh stopped a foreign process")
        self.assert_nothing_runs(besides=[foreign.pid])

        # The whole platform dies at once, like in a crash of the machine.
        self.start()
        for pid in agent_pids():
            if pid != foreign.pid:
                send_signal(pid, signal.SIGKILL)
        self.start()
        self.stop()
        self.assert_nothing_runs(besides=[foreign.pid])

    def test_failed_start(self):
        self.settings["START_TIMEOUT"] = "12"
        with socket.socket() as taken:
            taken.bind(("0.0.0.0", int(self.settings["API_PORT"])))
            taken.listen()
            started = time.monotonic()
            self.assertNotEqual(self.script("start", 60), 0, "start.sh reports success")
            self.assertLess(time.monotonic() - started, 40)
            self.assertTrue(wait_for(lambda: not agent_pids(), 2), "something still runs")
        self.settings["START_TIMEOUT"] = "40"
        self.start()

    def test_health(self):
        self.start()
        expected = {"status": "ok", "checks": {"redis": "ok", "registry": "ok"}}
        self.assertEqual(self.call("GET", "/readyz")[1], expected)

        def broken(check):
            """Not ready because of this check only, answered in time, and still alive."""
            started = time.monotonic()
            status, body, _ = self.call("GET", "/readyz")
            self.assertLess(time.monotonic() - started, 4)
            self.assertEqual((status, body["status"]), (503, "unavailable"))
            self.assertEqual([k for k, v in body["checks"].items() if v != "ok"], [check])
            self.assertEqual(self.call("GET", "/healthz")[0], 200)

        def recovered():
            return self.call("GET", "/readyz")[1] == expected

        process = self.pid("redis")
        os.kill(process, signal.SIGSTOP)
        try:
            broken("redis")
        finally:
            os.kill(process, signal.SIGCONT)
        self.assertTrue(wait_for(recovered, 5))

        registry = self.data_dir / "registry"
        if registry.exists():
            registry.rename(self.data_dir / "registry.away")
        registry.write_text("not a directory")
        broken("registry")
        registry.unlink()
        self.assertTrue(wait_for(recovered, 5))


# --- reward ------------------------------------------------------------------------------

GROUPS = {
    "training": TrainingTests, "registry": RegistryTests, "jobs": JobTests,
    "serving": ServingTests, "cache": CacheTests, "deploy": DeployTests,
}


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
            result = unittest.TextTestRunner(verbosity=2, durations=0).run(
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
