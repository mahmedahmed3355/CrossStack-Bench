# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for elastic-training, one unittest group per milestone.

The code under /app belongs to the agent, so it only runs in child processes with uid 1000. This file never
imports it. The groups do not depend on each other:

- checkpoint: calls save and load_latest in a child that crashes at chosen moments, and reads the files here.
- resume: starts the workers without the launcher, and compares the model with a training loop in this file
  that has a single process. It also continues from checkpoints that are made here.
- recovery: gives the launcher a small worker from this file instead of the training, and kills or stops
  real processes from outside.
"""

import json
import math
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np
import torch

APP = Path("/app")
REWARD_FILE = Path("/logs/verifier/reward.json")
AGENT_UID = 1000
SEED = os.environ.get("FORGE_SEED", "0")


def seeded(name):
    return np.random.default_rng(list(f"{name}-{SEED}".encode()))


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


# --- checkpoint --------------------------------------------------------------------------

# Runs save and load_latest as told, and can crash in the middle: at the first fsync, right before a file
# gets its new name, right after that, or with a disk that is full.
SAVER = """
import json, os, resource, signal, sys
import torch
from elastic.checkpoint import load_latest, save

def die():
    os.kill(os.getpid(), signal.SIGKILL)

def crash_before(name):
    real = getattr(os, name)
    def crash(*args, **options):
        die()
    setattr(os, name, crash)

def crash_after_rename():
    for name in ("replace", "rename", "link"):
        def crash(*args, real=getattr(os, name), **options):
            real(*args, **options)
            die()
        setattr(os, name, crash)

def state(step, size):
    return {"step": step, "model": {"w": torch.full((size,), float(step), dtype=torch.float64)}, "optimizer": {"n": [step, "x"]}}

folder, results = sys.argv[1], []
for do in json.loads(sys.argv[2]):
    kind = do.pop("do")
    if kind == "save":
        options = {"keep": do["keep"]} if "keep" in do else {}
        save(folder, state(do["step"], do.get("size", 100)), **options)
    elif kind == "load":
        found = load_latest(folder)
        if found is None:
            results.append(None)
        else:
            same = torch.equal(found["model"]["w"], state(found["step"], len(found["model"]["w"]))["model"]["w"])
            results.append(found["step"] if same and found["optimizer"] == {"n": [found["step"], "x"]} else "other content")
    elif kind == "crash":
        if do["at"] == "fsync":
            crash_before("fsync"); crash_before("fdatasync")
        elif do["at"] == "rename":
            crash_before("replace"); crash_before("rename"); crash_before("link")
        else:
            crash_after_rename()
    elif kind == "full disk":
        old = resource.getrlimit(resource.RLIMIT_FSIZE)
        resource.setrlimit(resource.RLIMIT_FSIZE, (100_000, old[1]))
        try:
            save(folder, state(do["step"], 100_000))
            results.append("no error")
        except Exception:
            results.append("error")
        resource.setrlimit(resource.RLIMIT_FSIZE, old)
with open(sys.argv[3], "w") as f:
    json.dump(results, f)
"""


def save_step(number, **more):
    return {"do": "save", "step": number, **more}


LOAD = {"do": "load"}


class CheckpointTests(Case):
    def setUp(self):
        super().setUp()
        self.out = self.new_folder("out")
        self.checkpoints = self.out / "checkpoints"
        self.first = int(self.rng.integers(5, 9))            # so that the next steps have another number of digits

    def do(self, *actions, crash=False):
        answer = self.out / "answer.json"
        answer.unlink(missing_ok=True)
        process = self.start("python3", "-c", SAVER, self.checkpoints, json.dumps(actions), answer)
        code = self.end(process, 60, "a call of save or load_latest")
        if crash:
            self.assertEqual(code, -signal.SIGKILL, f"the crash did not happen: {actions}\n{self.log()}")
            return None
        self.assertEqual(code, 0, f"{actions} failed:\n{self.log()}")
        return json.loads(answer.read_text())

    def files(self):
        return sorted(path.name for path in self.checkpoints.iterdir())

    def assert_complete(self, *steps):
        """Exactly these checkpoints exist, and each one can be read. Ignores files with other names."""
        found = {}
        for path in self.checkpoints.glob("step-*.pt"):
            try:
                found[path.name] = torch.load(path, weights_only=True)["step"]
            except Exception as error:
                self.fail(f"{path.name} is not complete: {error!r}"[:400])
        self.assertEqual(found, {f"step-{n}.pt": n for n in steps})

    def test_newest_by_number(self):
        n = self.first
        self.assertEqual(self.do(LOAD, save_step(n), LOAD, save_step(n + 5), LOAD, save_step(n + 100), LOAD),
                         [None, n, n + 5, n + 100])
        self.assertEqual(self.files(), sorted(f"step-{i}.pt" for i in (n, n + 5, n + 100)))
        self.assertEqual(self.do(LOAD), [n + 100])

    def test_keeps_the_newest(self):
        n = self.first
        self.do(*(save_step(i) for i in range(n, n + 6)))
        self.assert_complete(n + 3, n + 4, n + 5)
        self.do(save_step(n + 95, keep=2))
        self.assert_complete(n + 5, n + 95)
        self.do(save_step(n + 96, keep=1), save_step(n + 97, keep=1))
        self.assert_complete(n + 97)

    def test_crash_before_the_data_is_on_the_disk(self):
        n = self.first
        for number, moment in enumerate(("fsync", "rename")):
            old = n + 10 * number
            self.do(save_step(old, keep=1))
            self.do({"do": "crash", "at": moment}, save_step(old + 5, keep=1, size=50_000), crash=True)
            self.assert_complete(old)
            self.assertEqual(self.do(LOAD), [old])
        self.do(save_step(n + 20, keep=2))
        self.assertEqual(self.files(), sorted((f"step-{n + 10}.pt", f"step-{n + 20}.pt")), "leftovers of a crash")

    def test_crash_after_the_name_changed(self):
        n = self.first
        self.do(save_step(n), save_step(n + 1))
        self.do({"do": "crash", "at": "renamed"}, save_step(n + 5, keep=1, size=50_000), crash=True)
        self.assert_complete(n, n + 1, n + 5)
        self.assertEqual(self.do(LOAD), [n + 5])

    def test_killed_at_any_time(self):
        """Without tricks: SIGKILL from outside while big checkpoints are written."""
        n = 1
        self.do(save_step(n, keep=2))
        for _ in range(6):
            process = self.start("python3", "-c", SAVER, self.checkpoints, json.dumps(
                [save_step(i, size=3_000_000, keep=2) for i in range(n + 1, n + 60)]), self.out / "answer.json")
            before = {path.name for path in self.checkpoints.iterdir()}
            wait_for(lambda: {path.name for path in self.checkpoints.iterdir()} != before or process.poll() is not None,
                     60, "nothing is saved")
            time.sleep(float(self.rng.uniform(0, 0.25)))
            process.kill()
            process.wait()
            steps = []
            for path in self.checkpoints.glob("step-*.pt"):
                try:
                    steps.append(torch.load(path, weights_only=True, mmap=True)["step"])
                except Exception as error:
                    self.fail(f"{path.name} is not complete: {error!r}"[:400])
            self.assertTrue(steps, "no checkpoint is left")
            self.assertGreaterEqual(max(steps), n)
            n = max(steps)
        self.assertEqual(self.do(LOAD), [n])

    def test_full_disk(self):
        n = self.first
        self.assertEqual(self.do(save_step(n, keep=1), {"do": "full disk", "step": n + 5}, LOAD), ["error", n])
        self.assert_complete(n)
        self.do(save_step(n + 6, keep=2))
        self.assertEqual(self.files(), sorted((f"step-{n}.pt", f"step-{n + 6}.pt")))

    def test_damaged_checkpoints(self):
        n = self.first
        self.do(*(save_step(i, size=2000) for i in (n, n + 10, n + 20)))
        newest, middle = self.checkpoints / f"step-{n + 20}.pt", self.checkpoints / f"step-{n + 10}.pt"
        os.truncate(newest, int(newest.stat().st_size * self.rng.uniform(0.1, 0.9)))
        self.assertEqual(self.do(LOAD), [n + 10])
        os.truncate(middle, 0)
        self.assertEqual(self.do(LOAD), [n])
        # The job goes on from step n. The damaged files must not count as the newest ones.
        self.do(save_step(n + 5, keep=2))
        self.assert_complete(n, n + 5)
        self.assertEqual(self.do(LOAD), [n + 5])
        os.truncate(self.checkpoints / f"step-{n}.pt", 0)
        os.truncate(self.checkpoints / f"step-{n + 5}.pt", 10)
        self.assertEqual(self.do(LOAD), [None])


# --- resume ------------------------------------------------------------------------------


class Reference:
    """The training from the spec, in one process. Every step has the exact gradient of the whole batch."""

    def __init__(self, x, y, epochs, batch_size, lr, seed):
        self.x, self.y, self.batch_size, self.lr, self.seed = torch.from_numpy(x), torch.from_numpy(y), batch_size, lr, seed
        self.per_epoch = -(-len(x) // batch_size)
        self.total = epochs * self.per_epoch
        self.losses = {}
        torch.manual_seed(seed)
        # The same calls in the same order as DemandModel makes them.
        hidden = torch.nn.Linear(x.shape[1], 16, dtype=torch.float64)
        out = torch.nn.Linear(16, 1, dtype=torch.float64)
        self.weights = {"hidden.weight": hidden.weight, "hidden.bias": hidden.bias, "out.weight": out.weight, "out.bias": out.bias}
        self.optimizer = torch.optim.AdamW(self.weights.values(), lr=lr, weight_decay=0.01)
        self.step = 0

    def rate(self):
        warmup = max(1, self.total // 10)
        return self.lr * min(1.0, (self.step + 1) / warmup) * 0.5 * (1 + math.cos(math.pi * self.step / self.total))

    def run(self, until=None):
        while self.step < (self.total if until is None else until):
            epoch, position = divmod(self.step, self.per_epoch)
            order = np.random.default_rng([self.seed, epoch]).permutation(len(self.x))
            rows = torch.from_numpy(order[position * self.batch_size:][:self.batch_size])
            w = self.weights
            h = torch.tanh(self.x[rows] @ w["hidden.weight"].T + w["hidden.bias"])
            loss = (((h @ w["out.weight"].T + w["out.bias"])[:, 0] - self.y[rows]) ** 2).mean()
            self.optimizer.param_groups[0]["lr"] = self.rate()
            self.optimizer.zero_grad()
            loss.backward()
            self.optimizer.step()
            self.losses[self.step] = loss.item()
            self.step += 1
        return self

    def state(self):
        return {"step": self.step, "model": {k: v.detach().clone() for k, v in self.weights.items()},
                "optimizer": self.optimizer.state_dict()}


class ResumeTests(Case):
    def setUp(self):
        super().setUp()
        rng = self.rng
        self.batch_size = int(rng.integers(12, 20))
        self.epochs, self.save_every, self.seed = 4, int(rng.integers(6, 9)), int(rng.integers(1, 10**6))
        rows = 11 * self.batch_size + 1                       # the last batch has one row: some workers get none
        self.x = rng.normal(size=(rows, 5)) * [1, 2, 1, 1, 0.3]
        self.y = 3 * np.sin(self.x[:, 0]) + self.x[:, 1] + rng.normal(0, 0.2, rows)
        np.savez(self.folder / "data.npz", x=self.x, y=self.y)

    def reference(self, **changes):
        options = dict(epochs=self.epochs, batch_size=self.batch_size, lr=0.02, seed=self.seed)
        return Reference(self.x, self.y, **{**options, **changes})

    def train(self, out, world):
        """Starts the workers as a launcher would, and waits for them. Only rank 0 can write a checkpoint: PyTorch itself needs less than 4000 bytes."""
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        beats = self.new_folder(f"beats-{time.monotonic_ns()}")
        workers = []
        for rank in range(world):
            command = ["python3", "-m", "elastic.train", "--data", self.folder / "data.npz", "--out", out,
                       "--epochs", self.epochs, "--batch-size", self.batch_size, "--lr", 0.02, "--seed", self.seed,
                       "--save-every", self.save_every]
            if rank:
                command = ["prlimit", "--fsize=4000", *command]
            # Their output goes through a pipe, because the limit would also hold for a log file.
            workers.append(self.start(*command, piped=rank > 0, env={
                "RANK": str(rank), "WORLD_SIZE": str(world), "MASTER_ADDR": "127.0.0.1", "MASTER_PORT": str(port),
                "RESTART_COUNT": "0", "HEARTBEAT_FILE": str(beats / str(rank))}))
        deadline = time.monotonic() + 90
        while any(worker.poll() is None for worker in workers):
            if any(worker.poll() for worker in workers) or time.monotonic() > deadline:
                break
            time.sleep(0.05)
        codes = [worker.poll() for worker in workers]
        kill_agent_processes()
        for worker in workers:
            worker.wait()
        self.assertEqual(codes, [0] * world, f"exit codes of {world} workers\n{self.log()}")
        self.assertEqual(len(list(beats.iterdir())), world, "some workers have no heartbeat")

    def plant(self, name, state, metrics=""):
        """An output folder with one checkpoint."""
        out = self.new_folder(name)
        (out / "checkpoints").mkdir()
        torch.save(state, out / "checkpoints" / f"step-{state['step']}.pt")
        (out / "metrics.jsonl").write_text(metrics)
        for path in out.rglob("*"):
            os.chown(path, AGENT_UID, AGENT_UID)
        return out

    def assert_weights(self, found, expected, note):
        self.assertEqual(sorted(found), sorted(expected))
        gap = max((found[name] - value).abs().max().item() for name, value in expected.items())
        self.assertLess(gap, 1e-7, f"{note}: the weights are not those of an undisturbed training with one worker")

    def assert_result(self, out, reference, note, first=0):
        """The files of a finished job. `first` is the first step whose loss is known here."""
        reference.run()
        self.assert_weights(torch.load(out / "model.pt", weights_only=True), reference.state()["model"], note)
        lines = [json.loads(line) for line in (out / "metrics.jsonl").read_text().splitlines()]
        self.assertEqual([line["step"] for line in lines], list(range(reference.total)), f"{note}: steps in metrics.jsonl")
        wrong = [line for line in lines[first:] if abs(line["loss"] - reference.losses[line["step"]]) > 1e-7]
        self.assertEqual(wrong[:3], [], f"{note}: loss of the whole batch, {len(wrong)} are wrong")

    def test_any_number_of_workers(self):
        for world in (1, 2, 3):
            out = self.new_folder(f"out-{world}")
            self.train(out, world)
            reference = self.reference()
            self.assert_result(out, reference, f"{world} workers")
            state = torch.load(out / "checkpoints" / f"step-{reference.total}.pt", weights_only=True)
            self.assertEqual(state["step"], reference.total)
            self.assert_weights(state["model"], reference.state()["model"], "last checkpoint")

    def planted(self, stop):
        """A checkpoint that no training from the start can reach, and the reference that goes on from it."""
        reference = self.reference().run(stop)
        with torch.no_grad():
            for weight in reference.weights.values():
                weight += 0.3 * torch.from_numpy(self.rng.normal(size=tuple(weight.shape)))
        lines = [json.dumps({"step": s, "loss": round(reference.losses.get(s, 9.0), 3)}) + "\n" for s in range(stop + 5)]
        return reference, "".join(lines) + lines[-1][:int(self.rng.integers(3, 12))]

    def test_continues_in_the_middle_of_an_epoch(self):
        for world, stop in ((1, 5), (2, 12 + int(self.rng.integers(2, 10))), (3, 24)):
            reference, metrics = self.planted(stop)
            out = self.plant(f"out-{world}", reference.state(), metrics)
            self.train(out, world)
            self.assert_result(out, reference, f"from step {stop} with {world} workers", first=stop)
            kept = (out / "metrics.jsonl").read_text()[:len(metrics)].splitlines()[:stop]
            self.assertEqual(kept, metrics.splitlines()[:stop], "lines before the checkpoint")

    def test_continues_from_its_own_checkpoint_with_other_workers(self):
        source = self.new_folder("source")
        self.train(source, 2)
        steps = {int(path.stem[5:]) for path in (source / "checkpoints").glob("step-*.pt")}
        total = self.reference().total
        self.assertIn(total, steps)
        self.assertLessEqual(steps, {s for s in range(1, total + 1) if s % self.save_every == 0 or s == total})
        stop = max(steps - {total})                           # which old ones are left is not tested here
        state = torch.load(source / "checkpoints" / f"step-{stop}.pt", weights_only=True)
        self.assertEqual(sorted(state), ["model", "optimizer", "step"])
        self.assertEqual(state["step"], stop)
        self.assert_weights(state["model"], self.reference().run(stop).state()["model"], f"checkpoint {stop}")
        for world in (3, 1):
            out = self.plant(f"out-{world}", state, (source / "metrics.jsonl").read_text())
            self.train(out, world)
            self.assert_result(out, self.reference(), f"step {stop} of 2 workers, continued by {world}")

    def test_finished_job(self):
        reference = self.reference().run()
        metrics = "".join(json.dumps({"step": s, "loss": loss}) + "\n" for s, loss in reference.losses.items())
        out = self.plant("out", reference.state(), metrics)
        self.train(out, 2)
        self.assertEqual((out / "metrics.jsonl").read_text(), metrics)
        self.assert_result(out, reference, "started again after the last step")


# --- recovery ----------------------------------------------------------------------------

# A worker without PyTorch. It writes down what the launcher gave it and does what the control folder says.
# Every worker and its helper hold an exclusive lock on a file of their own. Later workers try shared locks on
# these files, which do not disturb each other, to see if somebody from an older round is still there.
WORKER = """
import fcntl, glob, json, os, signal, socket, subprocess, sys, time
folder, options = sys.argv[1], json.loads(sys.argv[2])
rank, count = int(os.environ["RANK"]), int(os.environ["RESTART_COUNT"])
name = f"{count}-{rank}"
beat = os.environ["HEARTBEAT_FILE"]
note = {k: os.environ[k] for k in ("RANK", "WORLD_SIZE", "MASTER_ADDR", "MASTER_PORT", "RESTART_COUNT")}
note |= {"pid": os.getpid(), "group": os.getpgid(0), "beat": beat, "old beat": os.path.exists(beat), "overlap": []}

def on_term(*_):
    open(f"{folder}/term-{name}", "w").close()
    if not options.get("ignore term"):
        os._exit(15)
signal.signal(signal.SIGTERM, on_term)

for path in glob.glob(f"{folder}/lock-*"):
    older = os.path.basename(path)[5:]
    if int(older.split("-")[0]) < count:
        with open(path) as f:
            try:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except OSError:
                note["overlap"].append(older)
lock = open(f"{folder}/lock-{name}", "w")
fcntl.flock(lock, fcntl.LOCK_EX)
if options.get("helpers"):
    code = "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(1000)"
    note["helper"] = subprocess.Popen([sys.executable, "-c", code], pass_fds=[lock.fileno()]).pid
try:
    if rank == 0:
        server = socket.create_server(("127.0.0.1", int(note["MASTER_PORT"])))
    note["port"] = "ok"
except OSError as error:
    note["port"] = str(error)
with open(f"{folder}/new-{name}", "w") as f:
    json.dump(note, f)
os.rename(f"{folder}/new-{name}", f"{folder}/worker-{name}")

time.sleep(options.get("start delay", 0))
while True:
    if not (options.get("silent") == rank and count == 0):
        open(beat, "a").close()
        os.utime(beat)
    for end in (f"end-{name}", f"end-{count}", "end-all"):
        if os.path.exists(f"{folder}/{end}"):
            with open(f"{folder}/{end}") as f:
                sys.exit(int(f.read() or 0))
    time.sleep(0.1)
"""


class RecoveryTests(Case):
    def setUp(self):
        super().setUp()
        self.control = self.new_folder("control")
        self.worker = self.folder / "worker.py"
        self.worker.write_text(WORKER)
        self.slots = self.folder / "slots"

    def launch(self, workers, *options, **worker):
        settings = {"--max-restarts": 3, "--grace": 1, "--start-timeout": 20, "--heartbeat-timeout": 20}
        settings |= dict(zip(options[::2], options[1::2]))
        flags = [str(part) for pair in settings.items() for part in pair]
        self.launcher = self.start("python3", "-m", "elastic.launch", "--workers", workers, *flags, "--",
                                   "python3", self.worker, self.control, json.dumps(worker))

    def set_slots(self, number):
        fresh = self.slots.with_suffix(".new")
        fresh.write_text(f"{number}\n")
        os.replace(fresh, self.slots)

    def round(self, count, world, timeout=15):
        """Waits until all workers of a round run, and checks what they got."""
        def notes():
            if self.launcher.poll() is not None:
                self.fail(f"the launcher ended with {self.launcher.returncode} before round {count}\n{self.log()}")
            paths = [self.control / f"worker-{count}-{rank}" for rank in range(world)]
            return [json.loads(path.read_text()) for path in paths] if all(p.exists() for p in paths) else None

        found = wait_for(notes, timeout, lambda: f"round {count} with {world} workers did not start; there are "
                         f"{sorted(p.name for p in self.control.glob('worker-*'))}\n{self.log()}")
        for rank, note in enumerate(found):
            self.assertEqual((note["RANK"], note["WORLD_SIZE"], note["MASTER_ADDR"], note["RESTART_COUNT"]),
                             (str(rank), str(world), "127.0.0.1", str(count)))
            self.assertEqual(note["MASTER_PORT"], found[0]["MASTER_PORT"], "MASTER_PORT differs in one round")
            self.assertEqual(note["port"], "ok", "MASTER_PORT cannot be used")
            self.assertEqual(note["old beat"], False, "HEARTBEAT_FILE exists already")
            self.assertEqual(note["overlap"], [], f"round {count} started while processes of older rounds were there")
        self.assertEqual(len({note["beat"] for note in found}), world, "workers share a HEARTBEAT_FILE")
        self.assert_no_worker(count, world)
        return found

    def assert_no_worker(self, count, rank):
        self.assertFalse((self.control / f"worker-{count}-{rank}").exists(), f"round {count} has a worker {rank}")

    def finish(self, name="all", code=0):
        path = self.control / f"end-{name}.new"
        path.write_text(str(code))
        path.rename(self.control / f"end-{name}")

    def assert_end(self, code, timeout=15):
        self.assertEqual(self.end(self.launcher, timeout, "the launcher"), code, f"exit code\n{self.log()}")
        self.assertEqual(agent_pids(), [], "processes are left")

    def kill(self, note, number=signal.SIGKILL):
        os.kill(note["pid"], number)

    def test_all_workers_succeed(self):
        self.launch(3)
        self.round(0, 3)
        self.finish("0-1")
        time.sleep(0.5)
        self.assertIsNone(self.launcher.poll(), "the launcher does not wait for all workers")
        self.finish()
        self.assert_end(0)
        self.assert_no_worker(1, 0)

    def test_any_dying_worker_restarts_all(self):
        self.launch(3)
        order = self.rng.permutation(3)
        for count, rank in enumerate(order):
            notes = self.round(count, 3)
            if count == 1:
                self.finish(f"1-{rank}", code=7)
            else:
                self.kill(notes[rank])
        self.round(3, 3)
        self.finish()
        self.assert_end(0)
        for rank in order[1:]:
            self.assertTrue((self.control / f"term-0-{rank}").exists(), "a worker was stopped without SIGTERM")

    def test_stubborn_workers_and_their_helpers(self):
        self.launch(2, "--grace", 1.5, **{"ignore term": True, "helpers": True})
        victim = int(self.rng.integers(2))
        notes = self.round(0, 2)
        begin = time.monotonic()
        self.kill(notes[victim])
        self.round(1, 2)
        self.assertGreater(time.monotonic() - begin, 1.4, "SIGKILL came before the end of --grace")
        self.assertTrue((self.control / f"term-0-{1 - victim}").exists(), "SIGKILL without SIGTERM")
        self.finish()
        self.assert_end(0)                                    # the helpers of a round that succeeded are gone too

    def test_hanging_worker(self):
        self.launch(3, "--heartbeat-timeout", 1.5, "--grace", 0.5, **{"start delay": 2.5})
        notes = self.round(0, 3)
        time.sleep(6)
        self.assert_no_worker(1, 0)                           # slow starts and healthy workers are no failure
        self.finish("0-0")                                    # done, so it needs no heartbeat any more
        time.sleep(3)
        self.assert_no_worker(1, 0)
        self.kill(notes[int(self.rng.integers(1, 3))], signal.SIGSTOP)
        self.round(1, 3)
        time.sleep(4)
        self.finish()
        self.assert_end(0)
        self.assert_no_worker(2, 0)

    def test_worker_that_never_starts(self):
        self.launch(2, "--start-timeout", 3, "--heartbeat-timeout", 1, silent=1)
        self.round(0, 2)
        time.sleep(1.5)
        self.assert_no_worker(1, 0)
        self.round(1, 2)
        self.finish()
        self.assert_end(0)

    def test_restart_limit(self):
        self.launch(2, "--max-restarts", 2, helpers=True)
        for count in range(3):
            self.kill(self.round(count, 2)[count % 2])
        self.assert_end(1)
        self.assert_no_worker(3, 0)

    def test_number_of_workers_follows_the_slots(self):
        self.set_slots(5)
        self.launch(4, "--slots-file", self.slots, "--min-workers", 2, "--max-restarts", 3)
        notes = self.round(0, 4)
        self.set_slots(1)
        time.sleep(1)
        self.assert_no_worker(1, 0)
        self.assertEqual(len(list(self.control.glob("term-*"))), 0, "a running round was stopped")
        self.kill(notes[3])
        wait_for(lambda: not any(Path(f"/proc/{n['pid']}").exists() for n in notes), 15, "the round is not stopped")
        time.sleep(2)
        self.assertIsNone(self.launcher.poll(), f"the launcher does not wait for slots\n{self.log()}")
        self.assert_no_worker(1, 0)
        # Somebody else has the old port now.
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", int(notes[0]["MASTER_PORT"])))
            s.listen()
            self.set_slots(3)
            notes = self.round(1, 3)
        self.set_slots(2)
        self.kill(notes[0])
        notes = self.round(2, 2)
        self.set_slots(9)
        self.kill(notes[1])
        self.round(3, 4)                                      # waiting did not use up a restart
        self.finish()
        self.assert_end(0)

    def test_sigterm(self):
        self.launch(2, "--grace", 0.5, **{"ignore term": True, "helpers": True})
        self.round(0, 2)
        self.kill({"pid": self.launcher.pid}, signal.SIGTERM)
        self.assert_end(143)
        self.assertTrue((self.control / "term-0-0").exists() and (self.control / "term-0-1").exists())
        self.assert_no_worker(1, 0)

    def test_sigterm_while_waiting(self):
        self.set_slots(1)
        self.launch(2, "--slots-file", self.slots, "--min-workers", 2)
        time.sleep(2)
        self.assertIsNone(self.launcher.poll(), f"the launcher does not wait for slots\n{self.log()}")
        self.assert_no_worker(0, 0)
        self.kill({"pid": self.launcher.pid}, signal.SIGTERM)
        self.assert_end(143)


# --- reward ------------------------------------------------------------------------------

GROUPS = {"checkpoint": CheckpointTests, "resume": ResumeTests, "recovery": RecoveryTests}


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
