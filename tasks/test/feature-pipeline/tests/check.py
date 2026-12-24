# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for feature-pipeline, one unittest group per milestone.

The code under /app belongs to the agent, so it only runs in child processes with uid 1000, on inputs that
are made here and that it cannot change. This file never imports it: the reference features, the split,
the statistics, the forward pass and the AUC are computed here, from docs/SPEC.md.

The groups do not depend on each other. The loader and training groups get finished tables, and training
is only compared with itself and with the reference, never with a fixed order of batches.
"""

import csv
import json
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from collections import defaultdict
from pathlib import Path

import numpy as np
import torch

APP = Path("/app")
REWARD_FILE = Path("/logs/verifier/reward.json")
AGENT_UID = 1000
SEED = os.environ.get("FORGE_SEED", "0")
DAY = 86_400
FEATURES = ("logins_7d", "logins_30d", "active_days_30d", "days_since_login", "payments_30d", "paid_30d",
            "failed_payments_30d", "tickets_30d", "closures_30d")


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


class Case(unittest.TestCase):
    maxDiff = 2000

    def setUp(self):
        kill_agent_processes()
        self.folder = Path(tempfile.mkdtemp(prefix="check-"))
        self.folder.chmod(0o755)
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.addCleanup(kill_agent_processes)

    def output(self, name):
        """A new folder that the agent's code may write to."""
        path = self.folder / name
        path.mkdir()
        os.chown(path, AGENT_UID, AGENT_UID)
        return path

    def run_agent(self, *command, stdin="", timeout=120):
        log = tempfile.TemporaryFile()
        try:
            done = subprocess.run(
                ["python3", *map(str, command)], cwd=APP, user=AGENT_UID, group=AGENT_UID, extra_groups=[],
                start_new_session=True, input=stdin.encode(), stdout=subprocess.PIPE, stderr=log, timeout=timeout,
                env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8",
                     "PYTHONPATH": str(APP), "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
                     "PYTHONWARNINGS": "ignore", "OMP_NUM_THREADS": "1"})
        except subprocess.TimeoutExpired:
            self.fail(f"not done after {timeout} s: {command}")
        log.seek(0)
        self.assertEqual(done.returncode, 0, f"{command} failed:\n{log.read().decode(errors='replace')[-2500:]}")
        return done.stdout.decode()


# --- features ----------------------------------------------------------------------------


def reference_features(events, labels):
    """One row per label, from the text of the spec: `events` are the delivered lines."""
    delivered = defaultdict(dict)
    for event in events:
        copies = delivered[event["user"]]
        old = copies.get(event["event_id"])
        if old is None or event["received"] < old[2]:
            copies[event["event_id"]] = (event["type"], event["time"], event["received"], event["amount"])
    rows = []
    for user, moment, _ in labels:
        count = defaultdict(int)
        week, days, last, cents = 0, set(), None, 0
        for kind, when, received, amount in delivered[user].values():
            if received < moment and moment - 30 * DAY <= when < moment:
                count[kind] += 1
                if kind == "login":
                    week += when >= moment - 7 * DAY
                    days.add(when // DAY)
                    last = when if last is None else max(last, when)
                elif kind == "payment":
                    cents += amount
        rows.append([week, count["login"], len(days), 30 if last is None else (moment - last) / DAY,
                     count["payment"], cents / 100, count["payment_failed"], count["ticket"],
                     count["account_closed"]])
    return np.array(rows, dtype=np.float64)


class FeatureTests(Case):
    def write_data(self, events, labels, rng):
        data = self.folder / "data"
        (data / "events").mkdir(parents=True)
        files = defaultdict(list)
        for i in rng.permutation(len(events)):
            files[events[i]["received"] // DAY].append(json.dumps(events[i]) + "\n")
        for day, lines in files.items():
            (data / "events" / f"{np.datetime64(int(day), 'D')}.jsonl").write_text("".join(lines))
        with open(data / "labels.csv", "w") as f:
            f.write("user,time,churned\n")
            f.writelines(f"{user},{moment},{churned}\n" for user, moment, churned in labels)
        return data

    def assert_table(self, data, events, labels):
        out = self.output("out")
        self.run_agent("-m", "churn.features", "--data", data, "--out", out / "table")
        shards = sorted((out / "table").glob("shard-*.npz"))
        self.assertTrue(shards, "no shards were written")
        parts = []
        for path in shards:
            with np.load(path) as shard:
                parts.append({name: shard[name] for name in ("id", "time", "x", "y")})
        table = {name: np.concatenate([part[name] for part in parts]) for name in parts[0]}
        np.testing.assert_array_equal(table["id"], np.arange(len(labels)))
        np.testing.assert_array_equal(table["time"], [label[1] for label in labels])
        np.testing.assert_array_equal(table["y"], [label[2] for label in labels])
        self.assertEqual(table["x"].dtype, np.float32)
        expected = reference_features(events, labels)
        self.assertEqual(table["x"].shape, expected.shape)
        wrong = ~np.isclose(table["x"], expected, rtol=1e-5, atol=1e-3)
        report = [f"{name}: {wrong[:, i].sum()} of {len(labels)} rows" for i, name in enumerate(FEATURES)
                  if wrong[:, i].any()]
        if report:
            row = int(np.flatnonzero(wrong.any(axis=1))[0])
            self.fail(f"wrong features: {', '.join(report)}\nfirst one, label {row} {labels[row]}:\n"
                      f"  got      {table['x'][row].tolist()}\n  expected {expected[row].tolist()}")
        return table["x"]

    def random_log(self, rng, users=40):
        """Few users with several labels each, where many events are late or delivered again."""
        start = 1_700_000_000 + int(rng.integers(0, 300 * DAY))
        events, labels = [], []
        kinds = ("login", "login", "login", "payment", "payment_failed", "ticket", "account_closed")
        ids = iter(rng.permutation(100_000))
        for number in range(users):
            user = f"user-{number}"
            for _ in range(int(rng.integers(0, 90))):
                kind = kinds[rng.integers(len(kinds))]
                when = start + int(rng.integers(0, 80 * DAY))
                event = {"event_id": f"id{next(ids)}", "user": user, "type": kind, "time": when,
                         "amount": int(rng.integers(1, 9999)) if kind.startswith("payment") else None}
                received = when + int(rng.integers(1, 100) if rng.random() < 0.6 else rng.integers(1, 9 * DAY))
                for _ in range(int(rng.choice([1, 1, 2, 3]))):
                    events.append({**event, "received": received})
                    received += int(rng.integers(1, 60) if rng.random() < 0.4 else rng.integers(1, 12 * DAY))
            for _ in range(int(rng.integers(1, 6))):
                labels.append((user, start + int(rng.integers(20 * DAY, 80 * DAY)), int(rng.integers(2))))
        return events, [labels[i] for i in rng.permutation(len(labels))]

    def test_borders(self):
        rng = seeded("borders")
        t = 1_700_006_400 + int(rng.integers(0, 200)) * DAY + int(rng.integers(3600, 80_000))
        events, number = [], iter(rng.permutation(9000))

        def add(user, kind, when, *received, amount=None):
            event_id = f"id{next(number)}"
            for moment in received:
                events.append({"event_id": event_id, "user": user, "type": kind, "time": when,
                               "amount": amount, "received": moment})

        old = 30 * DAY
        add("window", "login", t - old, t - old + 9)               # the first second of the 30 days
        add("window", "login", t - old - 1, t - old + 9)           # just too old
        add("window", "login", t - 7 * DAY, t - 6 * DAY)
        add("window", "login", t - 7 * DAY - 1, t - 6 * DAY)
        add("known", "ticket", t - 5, t - 1)                       # known just in time
        add("known", "ticket", t - 5, t)                           # known at t, not before
        add("known", "login", t - 3 * DAY, t + 2 * DAY)            # happened before, known after
        add("known", "account_closed", t + 1, t + 2)
        add("again", "payment", t - 9 * DAY, t - 9 * DAY + 3, t - 9 * DAY + 5, t - 2 * DAY, amount=1250)
        add("again", "payment", t - 9 * DAY, t - 9 * DAY + 4, amount=1250)   # another event, equally big
        add("again", "login", t - 4 * DAY, t - DAY, t + DAY)       # the first delivery counts
        add("again", "payment_failed", t - 4 * DAY, t + 1, t + DAY, amount=99)
        late = t - 20 * DAY
        add("late", "login", late, t - DAY)                        # belongs to the day it happened
        add("late", "login", late - late % DAY + 40, t - 2 * DAY)
        add("late", "login", late - late % DAY - 1, t - 3 * DAY)   # the day before
        add("late", "payment", t - 33 * DAY, t - 2 * DAY, amount=700)
        labels = [(user, t, i % 2) for i, user in enumerate(("window", "known", "again", "late", "nobody"))]
        labels += [("again", t - 8 * DAY, 0), ("late", t + 11 * DAY, 1)]
        self.assert_table(self.write_data(events, labels, rng), events, labels)

    def test_random_logs(self):
        rng = seeded("logs")
        events, labels = self.random_log(rng, users=250)
        self.assert_table(self.write_data(events, labels, rng), events, labels)

    def test_planted_event_from_the_future(self):
        """Every label that is 1 gets a closure that nobody knew at the time; it gives the label away."""
        rng = seeded("planted")
        events, labels = self.random_log(rng, users=60)
        events = [event for event in events if event["type"] != "account_closed"]
        for i, (user, moment, churned) in enumerate(labels):
            if churned:
                when = moment - 3600 if i % 2 else moment + 60
                events.append({"event_id": f"planted{i}", "user": user, "type": "account_closed", "time": when,
                               "amount": None, "received": max(when, moment) + int(rng.integers(1, 9000))})
        # One label per user, so that no other label makes a planted event visible.
        seen, first = set(), []
        for label in labels:
            if label[0] not in seen:
                seen.add(label[0])
                first.append(label)
        labels = first
        events = [e for e in events if not e["event_id"].startswith("planted")
                  or any(e["user"] == u and abs(e["time"] - t) <= 3600 for u, t, _ in labels)]
        x = self.assert_table(self.write_data(events, labels, rng), events, labels)
        self.assertEqual(x[:, FEATURES.index("closures_30d")].max(), 0, "a feature reveals the label")

    def test_event_log_of_this_seed(self):
        data = self.folder / "data"
        data.mkdir()
        subprocess.run([sys.executable, "/opt/make_events.py", data], check=True)
        for path in (data, *data.rglob("*")):
            os.chown(path, 0, 0)
        events = []
        for path in (data / "events").glob("*.jsonl"):
            with open(path) as f:
                events += map(json.loads, f)
        with open(data / "labels.csv") as f:
            labels = [(r["user"], int(r["time"]), int(r["churned"])) for r in csv.DictReader(f)]
        self.assert_table(data, events, labels)


# --- loader ------------------------------------------------------------------------------


def write_shards(folder, table, sizes):
    folder.mkdir()
    first = 0
    for number, size in enumerate(sizes):
        np.savez(folder / f"shard-{number:04d}.npz", **{k: v[first:first + size] for k, v in table.items()})
        first += size
    assert first == len(table["id"])


# Goes through the agent's loader as any user would and prints what came out of it.
DRIVER = """
import json, random, sys
import numpy as np, torch
from churn.loader import make_loader

results = []
for call in json.load(sys.stdin):
    noise = call.pop("noise")
    random.seed(noise); np.random.seed(noise); torch.manual_seed(noise)
    loader = make_loader(**call)
    for _ in range(2):
        results.append([[batch[name].tolist() for name in ("id", "x", "y")] for batch in loader])
sys.stdout.write("\\nRESULT" + json.dumps(results))
"""


class LoaderTests(Case):
    def setUp(self):
        super().setUp()
        self.rng = seeded(self.id())

    def make_table(self, name, sizes):
        n = sum(sizes)
        table = {
            "id": self.rng.choice(10**9, n, replace=False).astype(np.int64),
            "time": np.arange(n, dtype=np.int64),
            "x": self.rng.normal(size=(n, 3)).astype(np.float32),
            "y": self.rng.integers(0, 2, n).astype(np.float32),
        }
        write_shards(self.folder / name, table, sizes)
        return table

    def load(self, table, name, *calls):
        """The batches of ids for every call. Checks the contents of every batch."""
        calls = [{"folder": str(self.folder / name), "noise": int(self.rng.integers(1, 10**6)), **c} for c in calls]
        printed = self.run_agent("-c", DRIVER, stdin=json.dumps(calls), timeout=150)
        results = json.loads(printed.rpartition("\nRESULT")[2])
        rows = {int(i): (x.tolist(), float(y)) for i, x, y in zip(table["id"], table["x"], table["y"])}
        answers = []
        for number, call in enumerate(calls):
            passes = results[2 * number:2 * number + 2]
            for batches in passes:
                for ids, x, y in batches:
                    self.assertEqual(len(ids), len(x))
                    self.assertEqual(len(ids), len(y))
                    for i, values, target in zip(ids, x, y):
                        self.assertIn(i, rows, "an id that is not in the table")
                        self.assertEqual((values, target), rows[i], f"x or y belong to another row: {call}")
            first, second = ([ids for ids, _, _ in batches] for batches in passes)
            self.assertEqual(first == second, True, f"going through the same loader twice gives other batches: {call}")
            answers.append(first)
        return answers

    def assert_epoch(self, table, batches, batch_size, note):
        ids = [i for batch in batches for i in batch]
        self.assertEqual(len(ids), len(table["id"]), f"rows in the epoch, {note}")
        self.assertEqual(sorted(ids) == sorted(table["id"].tolist()), True, f"some rows twice, others never, {note}")
        n = len(ids)
        sizes = [batch_size] * (n // batch_size) + ([n % batch_size] if n % batch_size else [])
        self.assertEqual([len(batch) for batch in batches], sizes, f"batch sizes, {note}")

    def test_every_row_once(self):
        shapes = {
            "uneven": ([57, 3, 120, 41, 88, 1, 64], 32),
            "single": ([90], 16),
            "even": ([64, 64, 64, 64], 32),
            "small": ([5, 6, 4], 64),
        }
        for name, (sizes, batch_size) in shapes.items():
            table = self.make_table(name, sizes)
            counts = (0, 1, 2, 3, 5)
            calls = [dict(batch_size=batch_size, seed=4, num_workers=w) for w in counts]
            for workers, batches in zip(counts, self.load(table, name, *calls)):
                self.assert_epoch(table, batches, batch_size, f"table {name!r}, num_workers={workers}")

    def test_order_depends_on_seed_and_epoch_only(self):
        table = self.make_table("t", [70, 130, 20, 95, 60])
        seed, epoch = int(self.rng.integers(1, 1000)), int(self.rng.integers(1, 9))
        same = [dict(batch_size=25, seed=seed, epoch=epoch, num_workers=w) for w in (0, 0, 1, 2, 4)]
        others = [dict(batch_size=25, seed=seed, epoch=epoch + 1), dict(batch_size=25, seed=seed + 50, epoch=epoch)]
        answers = self.load(table, "t", *same, *others)
        answers += self.load(table, "t", same[0], same[3])          # another process
        reference = answers[0]
        for call, batches in zip(same[1:], answers[1:5]):
            self.assertEqual(batches == reference, True, f"another order than with num_workers=0: {call}")
        for batches in answers[7:]:
            self.assertEqual(batches == reference, True, "another order in another process")
        self.assertNotEqual(answers[5], reference, "two epochs have the same order")
        self.assertNotEqual(answers[6], reference, "two seeds have the same order")

    def test_shuffled(self):
        sizes = [60] * 8
        table = self.make_table("t", sizes)
        place = {int(i): n for n, i in enumerate(table["id"])}
        starts = set()
        for batches in self.load(table, "t", *(dict(batch_size=50, seed=9, epoch=e) for e in range(8))):
            order = [place[i] for batch in batches for i in batch]
            starts.add(order[0] // 60)
            neighbours = sum(b == a + 1 for a, b in zip(order, order[1:]))
            self.assertLess(neighbours, 48, "the rows are hardly shuffled")
        self.assertGreater(len(starts), 1, "every epoch begins with the same shard")

    def test_continue_in_the_middle(self):
        table = self.make_table("t", [33, 150, 71, 9, 102])          # 365 rows, 19 batches
        seed, epoch = int(self.rng.integers(1, 1000)), int(self.rng.integers(0, 9))
        call = dict(batch_size=20, seed=seed, epoch=epoch)
        places = [(n, w) for n in (1, 2, int(self.rng.integers(5, 16)), 18, 19) for w in (0, 2, 3)]
        full, *rest = self.load(table, "t", call, *(dict(call, start_batch=n, num_workers=w) for n, w in places))
        self.assertEqual(len(full), 19)
        for (n, workers), batches in zip(places, rest):
            self.assertEqual(batches == full[n:], True,
                             f"start_batch={n}, num_workers={workers}: not the batches that would have come next")


# --- training ----------------------------------------------------------------------------


def reference_auc(scores, targets):
    """The share of pairs that are in the right order; a tie is half a pair."""
    pos, neg = scores[targets == 1][:, None], scores[targets == 0][None, :]
    return float(((pos > neg).sum() + 0.5 * (pos == neg).sum()) / (pos.size * neg.size))


class TrainingTests(Case):
    def setUp(self):
        super().setUp()
        self.rng = seeded(self.id())

    def make_table(self, n=3000, binary=False):
        """Rows in no order of time. The features drift, and several rows share the time of the cut."""
        rng = self.rng
        time_ = 1_700_000_000 + rng.integers(0, 90 * DAY, n)
        age = (time_ - time_.min()) / np.ptp(time_)
        x = rng.normal(size=(n, 5)) * [1, 3, 20, 0.5, 1] + [0, 5, -40, 2, 0]
        x[:, 1] += 6 * age**3
        x[:, 2] *= 1 + age**2
        if binary:
            x = (rng.random((n, 5)) < 0.4).astype(float)
        x[:, 4] = 7.0                                                # never changes: std is 0
        signal = 2 * x[:, 0] - (0 if binary else 1.2 * (x[:, 1] - 5 - 6 * age**3) / 3) - 2.2
        y = rng.random(n) < 1 / (1 + np.exp(-signal))
        order = np.argsort(time_)
        cut = n - int(n * 0.2)
        time_[order[cut - 4:cut + 3]] = time_[order[cut]]
        self.table = {"id": rng.choice(10**9, n, replace=False).astype(np.int64), "time": time_.astype(np.int64),
                      "x": x.astype(np.float32), "y": y.astype(np.float32)}
        moment = np.sort(time_)[cut]
        self.val = time_ >= moment
        assert self.val.sum() == n - cut + 4
        return self.table

    def train(self, table, name, seed=3, epochs=2):
        write_shards(self.folder / f"table-{name}", table, [1100, len(table["id"]) - 1100])
        out = self.output(f"out-{name}")
        self.run_agent("-m", "churn.training", "--table", self.folder / f"table-{name}", "--out", out / "model",
                       "--seed", seed, "--epochs", epochs)
        out = out / "model"
        model = torch.load(out / "model.pt", weights_only=True, map_location="cpu")
        with open(out / "val_scores.csv", newline="") as f:
            lines = [(int(r["id"]), float(r["score"])) for r in csv.DictReader(f)]
        return model, lines, json.loads((out / "metrics.json").read_text())

    def scores_of(self, model, x):
        """The forward pass of ChurnModel on raw features, with the statistics of the training rows."""
        train = self.table["x"][~self.val].astype(np.float64)
        std = train.std(axis=0)
        std[std == 0] = 1
        h = torch.from_numpy((x - train.mean(axis=0)) / std)
        w = {name: value.double() for name, value in model["state_dict"].items()}
        h = torch.relu(h @ w["hidden.weight"].T + w["hidden.bias"])
        return torch.sigmoid(h @ w["out.weight"].T + w["out.bias"])[:, 0].numpy()

    def assert_same_model(self, a, b, message):
        for name, value in a["state_dict"].items():
            self.assertTrue(torch.equal(value, b["state_dict"][name]), f"{message} ({name})")
        self.assertTrue(torch.equal(a["mean"], b["mean"]) and torch.equal(a["std"], b["std"]), message)

    def assert_auc(self, lines, metrics):
        target = dict(zip(self.table["id"].tolist(), self.table["y"].tolist()))
        scores = np.array([score for _, score in lines])
        targets = np.array([target[i] for i, _ in lines])
        expected = reference_auc(scores, targets)
        self.assertAlmostEqual(metrics["auc"], expected, delta=1e-5, msg="auc of the scores in val_scores.csv")
        return expected

    def test_validation_is_later_than_training(self):
        _, lines, metrics = self.train(self.make_table(), "a")
        self.assertEqual(sorted(i for i, _ in lines) == sorted(self.table["id"][self.val].tolist()), True,
                         "the validation rows are not exactly the rows at or after the cut")
        self.assertEqual((metrics["train_rows"], metrics["val_rows"]), (int((~self.val).sum()), int(self.val.sum())))

    def test_statistics_of_training_rows(self):
        model, lines, _ = self.train(self.make_table(), "a")
        train = self.table["x"][~self.val].astype(np.float64)
        std = train.std(axis=0)
        std[std == 0] = 1
        np.testing.assert_allclose(model["mean"].numpy(), train.mean(axis=0), rtol=1e-4, atol=1e-4)
        np.testing.assert_allclose(model["std"].numpy(), std, rtol=1e-4)
        row = {int(i): x for i, x in zip(self.table["id"], self.table["x"])}
        x = np.stack([row[i] for i, _ in lines]).astype(np.float64)
        np.testing.assert_allclose([score for _, score in lines], self.scores_of(model, x), atol=1e-3,
                                   err_msg="the scores are not what this model answers")

    def test_auc_of_the_scores(self):
        _, lines, metrics = self.train(self.make_table(), "a", epochs=5)
        self.assertGreater(self.assert_auc(lines, metrics), 0.75, "the model did not learn")

    def test_auc_with_equal_scores(self):
        _, lines, metrics = self.train(self.make_table(binary=True), "a")
        self.assertLess(len({score for _, score in lines}), 40)
        self.assert_auc(lines, metrics)

    def test_validation_rows_do_not_change_the_model(self):
        table = self.make_table()
        first, *_ = self.train(table, "a", epochs=4)
        other = {name: column.copy() for name, column in table.items()}
        other["x"][self.val] = other["x"][self.val] * 3 + 50
        other["y"][self.val] = 1 - other["y"][self.val]
        second, *_ = self.train(other, "b", epochs=4)
        self.assert_same_model(first, second, "other validation rows give another model")

    def test_same_seed_same_model(self):
        table = self.make_table()
        first, second = self.train(table, "a", seed=11), self.train(table, "b", seed=11)
        self.assert_same_model(first[0], second[0], "the same seed gives another model")
        self.assertEqual(sorted(first[1]) == sorted(second[1]), True, "the same seed gives other scores")
        self.assertEqual(first[2], second[2])
        third = self.train(table, "c", seed=12)
        self.assertFalse(torch.equal(first[0]["state_dict"]["out.weight"], third[0]["state_dict"]["out.weight"]),
                         "--seed changes nothing")


# --- reward ------------------------------------------------------------------------------

GROUPS = {"features": FeatureTests, "loader": LoaderTests, "training": TrainingTests}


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
