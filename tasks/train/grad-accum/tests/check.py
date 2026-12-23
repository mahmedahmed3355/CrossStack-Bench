# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for grad-accum, one unittest group per milestone.

The code under /app belongs to the agent, so it never runs inside this process: it runs as
uid 1000 in a child process, and everything owned by that uid is killed between tests and
before the reward is written. The child hands its results over as JSON, never as a pickle.
"""

import json
import math
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import torch

APP = Path("/app")
TESTS = Path(__file__).resolve().parent
REWARD_FILE = Path("/logs/verifier/reward.json")
AGENT_UID = 1000
CASES = json.loads((TESTS / "cases.json").read_text())
DEFAULTS = {
    "momentum": 0.0, "weight_decay": 0.0, "max_grad_norm": None,
    "schedule": "constant", "warmup_updates": 0, "min_lr": 0.0,
}
torch.set_num_threads(1)


# --- reference ---------------------------------------------------------------------------


def make_dataset(num_samples, seed):
    """Hidden data, unlike data/train.csv. The noise grows, so batches differ a lot."""
    generator = torch.Generator().manual_seed(seed)
    x = torch.randn(num_samples, 3, generator=generator)
    noise = torch.randn(num_samples, generator=generator) * torch.linspace(0, 2, num_samples)
    y = x[:, 0] * x[:, 1] - 2 * x[:, 2] + noise
    return [[round(v, 5) for v in row] for row in torch.cat([x, y[:, None]], 1).tolist()]


def reference_rate(case, update, total):
    """The learning rate of SPEC.md for one update, counted from 1."""
    if case["schedule"] == "constant":
        return case["lr"]
    warmup = case["warmup_updates"]
    if update <= warmup:
        return case["lr"] * update / warmup
    p = (update - warmup) / (total - warmup)
    return case["min_lr"] + (case["lr"] - case["min_lr"]) * (1 + math.cos(math.pi * p)) / 2


def reference_run(case, rows):
    """Train as SPEC.md says, with one large batch per window instead of accumulation."""
    table = torch.tensor(rows)
    x, y = table[:, :-1], table[:, -1:]
    window = case["batch_size"] * case["accum_steps"]
    total = case["epochs"] * math.ceil(len(x) / window)

    torch.manual_seed(case["seed"])
    first = torch.nn.Linear(x.shape[1], case["hidden"])
    second = torch.nn.Linear(case["hidden"], 1)
    params = [first.weight, first.bias, second.weight, second.bias]
    velocity = [torch.zeros_like(p) for p in params]

    records = []
    for epoch in range(case["epochs"]):
        generator = torch.Generator().manual_seed(case["seed"] + epoch)
        for index in torch.randperm(len(x), generator=generator).split(window):
            loss = ((second(torch.tanh(first(x[index]))) - y[index]) ** 2).mean()
            grads = torch.autograd.grad(loss, params)
            norm = math.sqrt(sum(float((g ** 2).sum()) for g in grads))
            limit = case["max_grad_norm"]
            scale = min(1.0, limit / norm) if limit is not None else 1.0
            rate = reference_rate(case, len(records) + 1, total)
            with torch.no_grad():
                for p, g, v in zip(params, grads, velocity):
                    v.mul_(case["momentum"]).add_(g * scale + case["weight_decay"] * p)
                    p.sub_(rate * v)
            records.append({"update": len(records) + 1, "epoch": epoch, "lr": rate,
                            "loss": loss.item()})
    return records, [value for p in params for value in p.flatten().tolist()]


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


# Runs in the child: the command line of SPEC.md for every config, in one process because
# importing torch is slow. The hook sees the rate each optimizer update really uses.
RUNNER_SOURCE = """
import json, runpy, sys
import torch
from torch.optim.optimizer import register_optimizer_step_pre_hook
torch.set_num_threads(1)
rates = []
register_optimizer_step_pre_hook(
    lambda optimizer, args, kwargs: rates.append([float(g["lr"]) for g in optimizer.param_groups]))
for name in sys.argv[2:]:
    rates.clear()
    out = f"{sys.argv[1]}/{name}"
    argv, sys.argv = sys.argv, ["trainer", "--config", out + ".json", "--out", out]
    runpy.run_module("trainer", run_name="__main__")
    sys.argv = argv
    state = torch.load(out + "/model.pt", weights_only=True)
    with open(out + ".result", "w") as f:
        json.dump({"rates": rates, "weights": {k: v.flatten().tolist() for k, v in state.items()}}, f)
"""


class MilestoneTests(unittest.TestCase):
    """Runs every case of the milestone once; the tests then look at the results."""

    milestone = None

    @classmethod
    def setUpClass(cls):
        kill_agent_processes()
        cls.addClassCleanup(kill_agent_processes)
        cls.workdir = Path(tempfile.mkdtemp(prefix="trainer-check-"))
        cls.addClassCleanup(shutil.rmtree, cls.workdir, ignore_errors=True)
        cls.cases, cls.expected, cls.results = {}, {}, {}
        for name, case in CASES[cls.milestone].items():
            case = {**DEFAULTS, **case}
            rows = make_dataset(case.pop("samples"), case.pop("data_seed"))
            cls.cases[name] = case
            cls.expected[name] = reference_run(case, rows)
            data = cls.workdir / f"{name}.csv"
            data.write_text("\n".join(",".join(map(str, r)) for r in [["a", "b", "c", "y"], *rows]))
            config = cls.workdir / f"{name}.json"
            config.write_text(json.dumps({"data": str(data), **case}))
            data.chmod(0o644)
            config.chmod(0o644)
        os.chown(cls.workdir, AGENT_UID, AGENT_UID)

        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(cls.workdir), "LANG": "C.UTF-8",
            "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "OMP_NUM_THREADS": "1",
        }
        run = subprocess.Popen(
            ["python3", "-c", RUNNER_SOURCE, str(cls.workdir), *cls.cases],
            cwd=APP, env=env, user=AGENT_UID, group=AGENT_UID, extra_groups=[],
            start_new_session=True, stdin=subprocess.DEVNULL,
        )
        try:
            code = run.wait(timeout=90)
        except subprocess.TimeoutExpired:
            code = "timeout"
        kill_agent_processes()
        run.wait()
        if code != 0:
            raise AssertionError(f"the trainer failed (exit: {code})")
        for name in cls.cases:
            metrics = (cls.workdir / name / "metrics.jsonl").read_text().splitlines()
            result = json.loads((cls.workdir / f"{name}.result").read_text())
            cls.results[name] = {"metrics": [json.loads(line) for line in metrics], **result}

    def assert_close(self, actual, expected, tolerance, what):
        self.assertEqual(len(actual), len(expected), f"number of values: {what}")
        worst = max(abs(a - e) for a, e in zip(actual, expected))
        self.assertTrue(worst <= tolerance, f"{what}: off by up to {worst}")

    def check_weights(self, name):
        weights = self.results[name]["weights"]
        actual = [v for key in ("0.weight", "0.bias", "2.weight", "2.bias") for v in weights[key]]
        self.assert_close(actual, self.expected[name][1], 1e-4, "final weights")

    def check_metric(self, name, field, tolerance):
        self.assert_close([m[field] for m in self.results[name]["metrics"]],
                          [r[field] for r in self.expected[name][0]], tolerance, field)


# --- milestone 1: accumulation -----------------------------------------------------------


class AccumulationTests(MilestoneTests):
    """Constant learning rate only, so this group does not depend on the schedule."""

    milestone = "accumulation"

    def test_final_weights(self):
        for name in self.cases:
            with self.subTest(case=name):
                self.check_weights(name)

    def test_updates_and_losses(self):
        for name in self.cases:
            with self.subTest(case=name):
                self.check_metric(name, "update", 0)
                self.check_metric(name, "epoch", 0)
                self.check_metric(name, "loss", 1e-3)
                self.assertEqual(len(self.results[name]["rates"]), len(self.expected[name][0]))


# --- milestone 2: schedule ---------------------------------------------------------------


class ScheduleTests(MilestoneTests):
    """Does not depend on accumulation: every window is full, and weights are compared only
    where accum_steps is 1."""

    milestone = "schedule"

    def test_logged_rates(self):
        for name in self.cases:
            with self.subTest(case=name):
                self.check_metric(name, "lr", 1e-7)

    def test_rates_used_by_the_optimizer(self):
        for name in self.cases:
            with self.subTest(case=name):
                rates = self.results[name]["rates"]
                for group in range(len(rates[0])):
                    self.assert_close([r[group] for r in rates],
                                      [r["lr"] for r in self.expected[name][0]], 1e-7, "lr")

    def test_final_weights_without_accumulation(self):
        for name, case in self.cases.items():
            if case["accum_steps"] == 1:
                with self.subTest(case=name):
                    self.check_weights(name)


# --- reward ------------------------------------------------------------------------------

GROUPS = {"accumulation": AccumulationTests, "schedule": ScheduleTests}


def write_rewards(rewards):
    # Replace, never write through: uid 1000 may have left a link at this path.
    fresh = REWARD_FILE.with_suffix(".tmp")
    fresh.unlink(missing_ok=True)
    fresh.write_text(json.dumps(rewards))
    os.replace(fresh, REWARD_FILE)


def main():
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
