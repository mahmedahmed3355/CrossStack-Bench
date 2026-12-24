# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for report-cache, one unittest group per milestone.

The code under /app belongs to the agent, so it never runs inside this process: it runs as uid 1000
in child processes, and everything owned by that uid is killed between tests and before the reward is
written. The children replace `reports.compute.build_report` with a counting wrapper before they import
the rest, so the number of computations does not depend on anything the agent wrote.

The data comes from FORGE_SEED, like the data of the episode, but smaller. Every report is compared with
the reference in this file, never only with another answer of the library.
"""

import csv
import json
import os
import random
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

import redis

APP = Path("/app")
REWARD_FILE = Path("/logs/verifier/reward.json")
AGENT_UID = 1000
SEED = os.environ.get("FORGE_SEED", "0")
RNG = random.Random(f"check-{SEED}")
REGIONS = ("north", "south", "east", "west")


# --- reference ---------------------------------------------------------------------------


class Sales:
    """The sales as they must be, and the reports they give."""

    def __init__(self, folder):
        self.rates = json.loads((folder / "rates.json").read_text())
        self.rows = {}
        for region in REGIONS:
            with open(folder / f"{region}.csv", newline="") as f:
                self.rows[region] = {r["id"]: {**r, "units": int(r["units"]), "cents": int(r["cents"])}
                                     for r in csv.DictReader(f)}

    def update(self, region, sales):
        self.rows[region].update({s["id"]: s for s in sales})

    def report(self, region, currency="USD", group_by="product", filters=None):
        sums = {}
        for name in REGIONS if region == "all" else [region]:
            for row in self.rows[name].values():
                if all(row[field] in values for field, values in (filters or {}).items()):
                    units, cents = sums.get(row[group_by], (0, 0))
                    sums[row[group_by]] = units + row["units"], cents + row["cents"]
        rate = self.rates[currency]
        return {"region": region, "currency": currency, "group_by": group_by,
                "rows": [{"name": n, "units": u, "cents": c * rate // 10**6}
                         for n, (u, c) in sorted(sums.items())]}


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


# Runs in the child and answers one JSON request per line.
CHILD_SOURCE = """
import json, os, sys, threading, time
replies = os.fdopen(os.dup(1), "w")
os.dup2(2, 1)
import reports.compute as compute
build, guard = compute.build_report, threading.Lock()
calls, mode = [], {"before": 0, "after": 0, "fail": False}

def counted(*args, **kwargs):
    with guard:
        calls.append(1)
        now = dict(mode)
    time.sleep(now["before"])
    if now["fail"]:
        raise RuntimeError("made by the test")
    report = build(*args, **kwargs)
    time.sleep(now["after"])
    return report

compute.build_report = counted
from reports.cache import get_report
from reports.sales import update_sales

def ask(request, results, index):
    try:
        results[index] = get_report(**request)
    except Exception as error:
        results[index] = f"{type(error).__name__}: {error}"

def start(requests):
    results = [None] * len(requests)
    threads = [threading.Thread(target=ask, args=(r, results, i), daemon=True)
               for i, r in enumerate(requests)]
    for thread in threads:
        thread.start()
    return threads, results

def hammer(requests, stop):
    while not stop.is_set():
        for request in requests:
            ask(request, [None], 0)

running, stop = None, threading.Event()
for line in sys.stdin:
    command, value = json.loads(line)
    answer = None
    if command == "start":
        running = start(value)
    elif command == "join":
        for thread in running[0]:
            thread.join()
        answer = running[1]
    elif command == "mode":
        with guard:
            mode.update({"before": 0, "after": 0, "fail": False, **value})
    elif command == "calls":
        answer = len(calls)
    elif command == "update":
        update_sales(*value)
    elif command == "hammer":
        for _ in range(3):
            threading.Thread(target=hammer, args=(value, stop), daemon=True).start()
    elif command == "rest":
        stop.set()
    replies.write(json.dumps(answer) + "\\n")
    replies.flush()
"""


class Child:
    """A process that uses the library."""

    def __init__(self, test, **settings):
        self.proc = subprocess.Popen(
            ["python3", "-c", CHILD_SOURCE], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            **test.as_agent(**settings))
        test.addCleanup(self.close)

    def do(self, command, value=None, timeout=30):
        timer = threading.Timer(timeout, self.proc.kill)
        timer.start()
        try:
            self.proc.stdin.write(json.dumps([command, value]) + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
        except BrokenPipeError:
            line = ""
        finally:
            timer.cancel()
        if not line:
            raise AssertionError(f"no answer to {command!r} within {timeout} seconds, or a crash")
        return json.loads(line)

    def start(self, *requests):
        self.do("start", requests)

    def join(self, timeout=30):
        return self.do("join", timeout=timeout)

    def reports(self, *requests, timeout=30):
        """Ask for all of them at the same time."""
        self.start(*requests)
        return self.join(timeout)

    def close(self):
        self.proc.kill()
        self.proc.wait()
        self.proc.stdout.close()
        try:
            self.proc.stdin.close()
        except BrokenPipeError:
            pass


class MilestoneTests(unittest.TestCase):
    """Fresh data, a Redis of its own, and no leftovers from other tests."""

    def setUp(self):
        kill_agent_processes()
        self.workdir = Path(tempfile.mkdtemp(prefix="reports-check-"))
        self.addCleanup(shutil.rmtree, self.workdir, ignore_errors=True)
        self.addCleanup(kill_agent_processes)
        self.workdir.chmod(0o755)
        self.data = self.workdir / "data"
        subprocess.run(["python3", "-I", "/opt/make_data.py", str(self.data), "2500"], check=True,
                       env={"PATH": os.environ["PATH"], "FORGE_SEED": SEED})
        self.sales = Sales(self.data)

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        subprocess.Popen(
            ["redis-server", "--port", str(self.port), "--bind", "127.0.0.1", "--save", "",
             "--appendonly", "no"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            **self.as_agent())
        self.redis = redis.Redis(host="127.0.0.1", port=self.port, decode_responses=True)
        self.addCleanup(self.redis.close)
        deadline = time.monotonic() + 10
        while True:
            try:
                self.redis.ping()
                break
            except redis.ConnectionError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.05)

    def as_agent(self, **settings):
        """Popen arguments that run a command as uid 1000 in /app with a clean environment."""
        return dict(
            cwd=APP, user=AGENT_UID, group=AGENT_UID, extra_groups=[], start_new_session=True,
            env={
                "PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8",
                "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
                "DATA_DIR": str(getattr(self, "data", "/tmp")),
                "REDIS_PORT": str(getattr(self, "port", 0)), **settings,
            })

    def assert_reports(self, child, *requests, computed=None):
        """Ask one after the other, compare with the reference, and count the computations."""
        before = child.do("calls")
        for request in requests:
            with self.subTest(request=request):
                self.assertEqual(child.reports(request), [self.sales.report(**request)])
        if computed is not None:
            self.assertEqual(child.do("calls") - before, computed, f"computations for {requests}")


# --- milestone 1: keys -------------------------------------------------------------------


class KeyTests(MilestoneTests):
    """One request at a time, and the sales never change."""

    def test_different_requests(self):
        requests = [{"region": region, "currency": currency, "group_by": group}
                    for region in (*REGIONS, "all") for currency in ("USD", "EUR", "EGP")
                    for group in ("product", "month")]
        base = {"region": "north", "group_by": "month"}
        requests += [{**base, "filters": filters} for filters in (
            {"product": ["lamp"]}, {"product": ["desk"]}, {"product": ["lamp", "desk"]},
            {"product": ["lamp,desk"]}, {"product": ["lamp", "desk", "lamp,desk"]}, {"channel": ["web"]},
            {"product": ["lamp"], "channel": ["web"]}, {"product": ["lamp|channel=web"]},
            {"product": ["lamp:channel=['web']"]}, {"product": ["lamp', 'desk"]}, {"product": []},
            {"product": [""]}, {"channel": ["lamp"]})]
        requests += [{**base, "currency": "EUR", "filters": {"product": ["lamp"]}},
                     {"region": "north", "filters": {"product": ["lamp"]}}]
        RNG.shuffle(requests)
        child = Child(self)
        direct = Child(self, CACHE_ENABLED="0")
        for _ in range(2):
            self.assert_reports(child, *requests)
        self.assertEqual(child.do("calls"), len(requests), "one computation per report")
        self.assert_reports(direct, *RNG.sample(requests, 8), computed=8)

    def test_same_request_in_other_words(self):
        child = Child(self)
        same = [
            [{"region": "south"}, {"region": "south", "currency": "USD", "group_by": "product"},
             {"region": "south", "filters": {}}, {"region": "south", "filters": None}],
            [{"region": "east", "filters": f} for f in (
                {"product": ["lamp", "rug", "desk"], "channel": ["web", "shop"]},
                {"channel": ["web", "shop"], "product": ["lamp", "rug", "desk"]},
                {"product": ["desk", "lamp", "rug"], "channel": ["shop", "web"]},
                {"channel": ["shop", "web", "shop"], "product": ["rug", "rug", "desk", "lamp"]})]]
        for requests in same:
            self.assert_reports(child, *requests, computed=1)
        self.assert_reports(Child(self), *same[0], *same[1], computed=0)     # in another process

    def test_every_report_expires(self):
        child = Child(self)
        self.assert_reports(child, {"region": "north"}, {"region": "all", "currency": "EUR"},
                            {"region": "west", "filters": {"channel": ["web"]}}, computed=3)
        keys = self.redis.keys("report:*")
        self.assertEqual(len(keys), 3, f"keys of three reports: {self.redis.keys()}")
        for key in keys:
            self.assertTrue(60 <= self.redis.ttl(key) <= 300, f"TTL of {key}: {self.redis.ttl(key)}")


# --- milestone 2: stampede ---------------------------------------------------------------


class StampedeTests(MilestoneTests):
    """Reports that only differ in the region, and sales that never change."""

    def test_one_process(self):
        child = Child(self)
        child.do("mode", {"before": 0.5})
        reports = child.reports(*[{"region": "north"}] * 20)
        self.assertEqual(reports, [self.sales.report("north")] * 20)
        self.assertEqual(child.do("calls"), 1, "computations for 20 threads")

    def test_many_processes(self):
        children = [Child(self) for _ in range(4)]
        for child in children:
            child.do("mode", {"before": 0.7})
        for child in children:
            child.start(*[{"region": "south"}] * 5)
        for child in children:
            self.assertEqual(child.join(), [self.sales.report("south")] * 5)
        self.assertEqual(sum(child.do("calls") for child in children), 1, "computations")

    def test_different_reports_at_the_same_time(self):
        child = Child(self)
        child.do("mode", {"before": 2})
        started = time.monotonic()
        self.assertEqual(child.reports(*[{"region": r} for r in REGIONS]),
                         [self.sales.report(r) for r in REGIONS])
        self.assertLess(time.monotonic() - started, 4, "different reports wait for each other")

    def test_the_computing_process_dies(self):
        dying, other = Child(self), Child(self)
        dying.do("mode", {"before": 60})
        dying.start({"region": "west"})
        deadline = time.monotonic() + 5
        while dying.do("calls") == 0 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(dying.do("calls"), 1)
        other.start(*[{"region": "west"}] * 5)
        time.sleep(0.3)
        dying.proc.kill()
        self.assertEqual(other.join(timeout=14), [self.sales.report("west")] * 5)
        self.assertEqual(other.do("calls"), 1, "computations after the death of a process")

    def test_an_error_does_not_block(self):
        child = Child(self)
        child.do("mode", {"fail": True})
        self.assertEqual(child.reports({"region": "east"}), ["RuntimeError: made by the test"])
        child.do("mode", {})
        started = time.monotonic()
        self.assert_reports(Child(self), {"region": "east"}, computed=1)
        self.assertLess(time.monotonic() - started, 3, "the next request had to wait")


# --- milestone 3: invalidation -----------------------------------------------------------


class InvalidationTests(MilestoneTests):
    """One request at a time for a report, and reports that only differ in the region."""

    def change(self, child, region):
        """New sales and corrected ones, through the library."""
        known = RNG.sample(sorted(self.sales.rows[region]), 3)
        sales = [{"id": id_, "month": f"2026-{RNG.randrange(1, 13):02d}", "product": RNG.choice(("lamp", "rug")),
                  "channel": "web", "units": RNG.randrange(1, 50), "cents": RNG.randrange(10**6, 10**7)}
                 for id_ in (*known, f"{region}-new-{RNG.randrange(10**9)}")]
        child.do("update", [region, sales])
        self.sales.update(region, sales)

    def test_changed_sales(self):
        self.redis.set("other-program:data", "keep me")
        children = [Child(self), Child(self)]
        everything = [{"region": region} for region in (*REGIONS, "all")]
        self.assert_reports(children[0], *everything, computed=5)
        self.assert_reports(children[1], *everything, computed=0)
        for number, region in enumerate(("south", "north", "south", "west")):
            writer, reader = children[number % 2], children[1 - number % 2]
            self.change(writer, region)
            changed = [{"region": region}, {"region": "all"}]
            self.assert_reports(reader, *changed, computed=2)
            self.assert_reports(writer, *changed, computed=0)
            self.assert_reports(reader, *[r for r in everything if r not in changed], computed=0)
        self.assertEqual(self.redis.get("other-program:data"), "keep me")
        self.assert_reports(Child(self), *everything, computed=0)            # a process that starts later

    def test_change_while_computing(self):
        slow, writer = Child(self), Child(self)
        slow.do("mode", {"after": 1.2})                 # it has the old sales, but is not done yet
        slow.start({"region": "east"}, {"region": "all"})
        time.sleep(0.6)
        self.change(writer, "east")
        slow.join()
        slow.do("mode", {})
        for child in (slow, writer):
            self.assert_reports(child, {"region": "east"}, {"region": "all"})

    def test_changes_under_load(self):
        writer, reader, load = Child(self), Child(self), Child(self)
        load.do("hammer", [{"region": "north"}])
        for _ in range(15):
            self.change(writer, "north")
            self.assert_reports(reader, {"region": "north"})
        load.do("rest")


# --- reward ------------------------------------------------------------------------------

GROUPS = {"keys": KeyTests, "stampede": StampedeTests, "invalidation": InvalidationTests}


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
