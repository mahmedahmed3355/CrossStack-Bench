# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for metrics-exporter, one unittest group per milestone.

The code under /app belongs to the agent, so it never runs inside this process: each check runs a
snippet of this file as uid 1000 in a child process, which imports the library and hands its results
back as JSON. Everything owned by that uid is killed between tests and before the reward is written.
The metrics, label values and amounts are random on every run; the expected pages and samples come
from the reference in this file. The groups do not depend on each other: the histogram checks read
samples, not the page, and the thread checks only use numbers that the other bugs leave alone.
"""

import json
import math
import os
import random
import signal
import subprocess
import time
import unittest
from pathlib import Path

APP = Path(os.environ.get("APP_DIR", "/app"))
REWARD_FILE = Path(os.environ.get("REWARD_FILE", "/logs/verifier/reward.json"))
AGENT_UID = 1000
SEED = int(os.environ.get("CHECK_SEED") or int.from_bytes(os.urandom(4), "big"))   # rerun one: CHECK_SEED=
RNG = random.Random(SEED)


# --- the child process -------------------------------------------------------------------

RUNNER = """
import json, sys
request = json.loads(sys.stdin.read())
replies = sys.stdout
sys.stdout = sys.stderr
sys.setswitchinterval(request["switch"])
space = {"args": request["args"]}
exec(request["code"], space)
replies.write(json.dumps(space["result"]))
"""

# Shared by the snippets: run `call` and say whether it raised ValueError (anything else is an error).
RAISES = """
def raises(call):
    try:
        call()
    except ValueError:
        return True
    return False
"""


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


def run(code, args=None, switch=0.005, timeout=120):
    """The snippet's `result`, computed by the library under /app in a process of uid 1000."""
    request = json.dumps({"code": RAISES + code, "args": args, "switch": switch})
    try:
        proc = subprocess.run(
            ["python3", "-c", RUNNER], input=request, capture_output=True, text=True, timeout=timeout,
            cwd=APP, user=AGENT_UID, group=AGENT_UID, extra_groups=[], start_new_session=True,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8",
                 "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(APP)},
        )
    except subprocess.TimeoutExpired:
        raise AssertionError(f"the library hung (more than {timeout} s)") from None
    finally:
        kill_agent_processes()
    if proc.returncode != 0:
        raise AssertionError("the child process failed:\n" + proc.stderr[-3000:])
    return json.loads(proc.stdout)


# --- reference ---------------------------------------------------------------------------


def ref_value(value):
    value = float(value)
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "+Inf" if value > 0 else "-Inf"
    return repr(value)


def ref_page(families):
    """families: [(name, help, type, [(sample name, [(label, value)], value)])], in registration order."""
    out = []
    for name, help_text, kind, samples in families:
        out.append(f"# HELP {name} {help_text.replace(chr(92), chr(92) * 2).replace(chr(10), chr(92) + 'n')}\n")
        out.append(f"# TYPE {name} {kind}\n")
        for sample, labels, value in samples:
            text = ",".join(
                f'{k}="' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
                for k, v in labels)
            out.append(f"{sample}{'{' + text + '}' if labels else ''} {ref_value(value)}\n")
    return "".join(out)


def metric_name(prefix=""):
    first = RNG.choice("abcdefghijklmnopqrstuvwxyz_:")
    rest = "".join(RNG.choice("abcdefghijklmnopqrstuvwxyz0123456789_:") for _ in range(RNG.randint(2, 10)))
    return prefix + first + rest


def label_value():
    pieces = ["a", "b", "z", "0", "9", " ", "-", ".", "/", '"', "\\", "\n", "é", "{", "}", "=", ",", "ü"]
    return "".join(RNG.choice(pieces) for _ in range(RNG.randint(0, 8)))


def help_text():
    pieces = ["Requests", " ", "in", "seconds", ".", '"', "\\", "\n", "\\n", "{", "#", "é"]
    return "".join(RNG.choice(pieces) for _ in range(RNG.randint(1, 10)))


def unique_names(count, prefix=""):
    names = []
    while len(names) < count:
        name = metric_name(prefix)
        if name not in names and name.lstrip("_:")[:1] not in ("",):
            names.append(name)
    return names


# --- milestone 1: format -----------------------------------------------------------------

PAGE_SNIPPET = """
from metrics import Counter, Gauge, Registry
registry = Registry()
for name, help_text, kind, labelnames, ops in args:
    metric = (Counter if kind == "counter" else Gauge)(name, help_text, labelnames, registry=registry)
    for values, op, amount in ops:
        target = metric.labels(**dict(zip(labelnames, values))) if labelnames else metric
        getattr(target, op)(amount)
result = registry.expose()
"""


class FormatTests(unittest.TestCase):
    def setUp(self):
        kill_agent_processes()

    def random_families(self):
        families, plan = [], []
        for name in unique_names(RNG.randint(3, 6)):
            kind = RNG.choice(["counter", "gauge"])
            labelnames = RNG.sample(["method", "code", "path", "zone", "a_b", "_x", "Le2"], RNG.randint(0, 3))
            help_ = help_text()
            children, ops = {}, []
            child_count = RNG.randint(1, 4) if labelnames else 1
            keys = []
            while len(keys) < child_count:
                key = tuple(label_value() for _ in labelnames)
                if key not in keys:
                    keys.append(key)
            for _ in range(RNG.randint(1, 12)):
                key = RNG.choice(keys)
                if kind == "counter":
                    op, amount = "inc", RNG.choice([1, 2, 0.5, 0.25, 0, 1000000, 1e-05])
                    children[key] = children.get(key, 0.0) + float(amount)
                else:
                    op = RNG.choice(["inc", "dec", "set"])
                    amount = RNG.choice([1, 3, 0.5, -2, 1e-05, 1e20, math.inf, -math.inf, math.nan]) \
                        if op == "set" else RNG.choice([1, 2, 0.5, 0.125])
                    old = children.get(key, 0.0)
                    children[key] = float(amount) if op == "set" else old + (amount if op == "inc" else -amount)
                ops.append((list(key), op, amount))
            if not labelnames:
                children.setdefault((), 0.0)
            sample = name + ("_total" if kind == "counter" else "")
            samples = [(sample, list(zip(labelnames, key)), value) for key, value in children.items()]
            families.append((name, help_, kind, samples))
            plan.append((name, help_, kind, labelnames, ops))
        return families, plan

    def test_random_pages(self):
        for _ in range(4):
            families, plan = self.random_families()
            self.assertEqual(run(PAGE_SNIPPET, plan), ref_page(families))

    def test_infinite_values(self):
        """+Inf and -Inf are spelled out on every page, not only when a random page happens to hold one."""
        name, other = unique_names(2)
        help_ = help_text()
        plan = [(name, help_, "gauge", ["zone"], [(["up"], "set", math.inf), (["down"], "set", -math.inf)]),
                (other, help_, "gauge", [], [([], "set", -math.inf)])]
        families = [(name, help_, "gauge", [(name, [("zone", "up")], math.inf), (name, [("zone", "down")], -math.inf)]),
                    (other, help_, "gauge", [(other, [], -math.inf)])]
        page = run(PAGE_SNIPPET, plan)
        self.assertEqual(page, ref_page(families))
        self.assertIn(" +Inf\n", page)
        self.assertIn(" -Inf\n", page)

    def test_empty_registry(self):
        self.assertEqual(run("from metrics import Registry\nresult = Registry().expose()"), "")

    def test_other_collectors(self):
        """Anything with name, help, type and collect() is shown as it comes, labels in its order."""
        name = metric_name("job:")
        samples = [(name + "_x", [("zone", label_value()), ("app", label_value())], RNG.choice([1, -0.5, math.inf])),
                   (name, [], RNG.choice([math.nan, 7, 2.5e-07]))]
        code = """
from metrics import Registry
class Custom:
    name, help, type = args[0], args[1], "untyped"
    def collect(self):
        return [(n, dict(labels), float(v)) for n, labels, v in args[2]]
registry = Registry()
registry.register(Custom())
result = registry.expose()
"""
        help_ = help_text()
        self.assertEqual(run(code, [name, help_, samples]), ref_page([(name, help_, "untyped", samples)]))

    def test_invalid_calls(self):
        code = """
from metrics import Counter, Gauge, Registry
registry = Registry()
good = Counter("jobs", "Jobs.", ["queue", "state"], registry=registry)
plain = Gauge("temperature", "Degrees.", registry=registry)
child = good.labels(queue="q", state=200)
child.inc(3)
result = {
    "bad names": [raises(lambda n=n: Counter(n, "x")) for n in ["1abc", "a-b", "", "a b", "é"]],
    "bad labels": [raises(lambda l=l: Gauge("ok_" + str(i), "x", [l])) for i, l in enumerate(["a-b", "1x", "", "x y"])],
    "fine names": [not raises(lambda n=n: Counter(n, "x")) for n in ["a", "_b", ":c", "d:e_9", "A1"]],
    "twice": raises(lambda: Counter("jobs", "again", registry=registry)),
    "missing label": raises(lambda: good.labels(queue="q")),
    "extra label": raises(lambda: good.labels(queue="q", state="s", other="o")),
    "wrong label": raises(lambda: good.labels(queue="q", status="s")),
    "no labels given": raises(lambda: good.inc()),
    "labels on plain": raises(lambda: plain.labels(x="1")),
    "negative": raises(lambda: child.inc(-1)),
    "same child": good.labels(state="200", queue="q") is child,
    "samples": good.collect(),
}
"""
        result = run(code)
        self.assertEqual(result["bad names"], [True] * 5, "invalid metric names are accepted")
        self.assertEqual(result["bad labels"], [True] * 4, "invalid label names are accepted")
        self.assertEqual(result["fine names"], [True] * 5, "valid names are rejected")
        for key in ["twice", "missing label", "extra label", "wrong label", "no labels given",
                    "labels on plain", "negative"]:
            self.assertTrue(result[key], f"{key}: no ValueError")
        self.assertTrue(result["same child"], "the same label values must give the same child")
        self.assertEqual(result["samples"], [["jobs_total", {"queue": "q", "state": "200"}, 3.0]],
                         "a negative inc() must change nothing")


# --- milestone 2: histogram --------------------------------------------------------------

HISTOGRAM_SNIPPET = """
from metrics import Histogram
buckets, labelnames, observations = args
metric = Histogram("latency_seconds", "Latency.", buckets, labelnames) if buckets is not None \\
    else Histogram("latency_seconds", "Latency.", labelnames=labelnames)
for values, value in observations:
    (metric.labels(**dict(zip(labelnames, values))) if labelnames else metric).observe(value)
result = metric.collect()
"""

DEFAULT_BUCKETS = [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10]


def ref_histogram(bounds, labelnames, observations):
    bounds = [float(b) for b in bounds]
    if bounds[-1] != math.inf:
        bounds.append(math.inf)
    children = {}
    for values, value in observations:
        children.setdefault(tuple(values), []).append(value)
    if not labelnames:
        children.setdefault((), [])
    samples = []
    for key, values in children.items():
        labels = list(zip(labelnames, key))
        for bound in bounds:
            samples.append(("latency_seconds_bucket", labels + [("le", bound)], float(sum(v <= bound for v in values))))
        samples.append(("latency_seconds_sum", labels, math.fsum(values)))
        samples.append(("latency_seconds_count", labels, float(len(values))))
    return samples


class HistogramTests(unittest.TestCase):
    def setUp(self):
        kill_agent_processes()

    def check(self, buckets, labelnames, observations):
        actual = run(HISTOGRAM_SNIPPET, [buckets, labelnames, observations])
        expected = ref_histogram(buckets if buckets is not None else DEFAULT_BUCKETS, labelnames, observations)
        self.assertEqual(len(actual), len(expected), f"{len(actual)} samples instead of {len(expected)}")
        for (name, labels, value), (want_name, want_labels, want) in zip(actual, expected):
            self.assertEqual(name, want_name)
            # the text of `le` belongs to the format milestone; here only its number counts
            self.assertEqual(list(labels), [k for k, _ in want_labels])
            for key, want_value in want_labels:
                if key == "le":
                    self.assertEqual(float(labels["le"]), want_value, "wrong bound in le")
                else:
                    self.assertEqual(labels[key], want_value)
            self.assertTrue(math.isclose(value, want, rel_tol=1e-9, abs_tol=1e-9),
                            f"{name} {labels}: {value}, expected {want}")

    def random_case(self):
        bounds = sorted(RNG.sample([0.001, 0.01, 0.1, 0.2, 0.5, 1, 2, 3, 10, 60, 300], RNG.randint(1, 6)))
        labelnames = RNG.sample(["method", "route", "status"], RNG.randint(0, 2))
        keys = [[RNG.choice(["GET", "POST", "/a", "/b", "500"]) for _ in labelnames] for _ in range(3)]
        observations = []
        for _ in range(RNG.randint(1, 60)):
            value = RNG.choice([RNG.choice(bounds), RNG.uniform(-1, 400), RNG.choice(bounds) * 1.0000001, 0.0])
            observations.append([RNG.choice(keys), value])
        return bounds, labelnames, observations

    def test_random_histograms(self):
        for _ in range(5):
            self.check(*self.random_case())

    def test_values_on_the_bounds(self):
        self.check([1, 2, 5], [], [[[], v] for v in [1, 1, 2, 5, 5, 5, 0.5, 7]])

    def test_explicit_inf_bound_and_defaults(self):
        self.check([0.5, 1, math.inf], [], [[[], v] for v in [0.5, 2, 1e9]])
        self.check(None, ["job"], [[["a"], v] for v in [0.005, 0.3, 11, 2.5]])

    def test_empty_histogram(self):
        self.check([1, 10], [], [])

    def test_invalid_histograms(self):
        code = """
from metrics import Histogram
result = [raises(lambda: Histogram("h1", "x", (1, 1))), raises(lambda: Histogram("h2", "x", (2, 1))),
          raises(lambda: Histogram("h3", "x", (1, 2), ["le"])), raises(lambda: Histogram("h4", "x", (1, 2), ["a", "le"]))]
"""
        self.assertEqual(run(code), [True] * 4, "repeated or decreasing bounds, or an le label, must be rejected")


# --- milestone 3: threads ----------------------------------------------------------------

# A tiny switch interval makes the interpreter change threads every few bytecodes. On top of that,
# YIELD makes a random 5% of the calls made inside the library pause for a moment while the other
# threads run, so an unguarded read-then-write with any call in between loses updates on every
# Python version and machine, not only by chance.
SWITCH = 1e-6
YIELD = """
import os, random, threading, time
import metrics as _metrics
_LIBRARY = os.path.dirname(os.path.abspath(_metrics.__file__))
def _give_way(frame, event, arg):
    if event in ("call", "c_call") and frame.f_code.co_filename.startswith(_LIBRARY) and random.random() < 0.05:
        time.sleep(0.00002)
threading.setprofile(_give_way)
"""

COUNTS_SNIPPET = YIELD + """
import threading
from metrics import Counter, Gauge
threads, per_thread = args
total = Counter("done", "Done.")
by_key = Counter("by_key", "By key.", ["key"])
level = Gauge("level", "Level.")
start = threading.Barrier(threads)
def work(n):
    start.wait()
    for i in range(per_thread):
        total.inc()
        by_key.labels(key=str((i * 7 + n) % 5)).inc(2)
        level.inc(3)
        level.dec()
workers = [threading.Thread(target=work, args=(n,)) for n in range(threads)]
for w in workers: w.start()
for w in workers: w.join()
result = {"total": total.collect()[0][2], "level": level.collect()[0][2],
          "by_key": sorted((labels["key"], value) for _, labels, value in by_key.collect())}
"""

CHILDREN_SNIPPET = YIELD + """
import threading
from metrics import Counter
threads, rounds, keys = args
metric = Counter("hits", "Hits.", ["user"])
counts = []
for round_ in range(rounds):
    start = threading.Barrier(threads)
    def work(n):
        start.wait()
        for k in range(keys):
            metric.labels(user=f"{round_}-{k}").inc()
    workers = [threading.Thread(target=work, args=(n,)) for n in range(threads)]
    for w in workers: w.start()
    for w in workers: w.join()
samples = metric.collect()
result = {"children": len(samples), "values": sorted(set(value for _, _, value in samples))}
"""

SCRAPE_SNIPPET = YIELD + """
import threading, time
from metrics import Counter, Histogram, Registry
seconds, writers = args
registry = Registry()
made = Counter("made", "Children made while scraping.", ["id"], registry=registry)
latency = Histogram("latency", "Latency.", (0.5, 2), registry=registry)
stop = threading.Event()
errors, bad = [], []
def make():
    i = 0
    while not stop.is_set():
        made.labels(id=str(i)).inc()
        i += 1
def observe():
    while not stop.is_set():
        latency.observe(1.0)
def scrape():
    while not stop.is_set():
        try:
            registry.expose()
        except Exception as exc:
            errors.append(repr(exc))
def snapshot():
    while not stop.is_set():
        try:
            samples = {name: value for name, labels, value in latency.collect()
                       if not (name.endswith("_bucket") and float(labels["le"]) != 2.0)}
            # every observation is 1.0: the sum, the count and the bucket of 2 must agree
            values = {samples["latency_sum"], samples["latency_count"], samples["latency_bucket"]}
            if len(values) != 1:
                bad.append(sorted(values))
        except Exception as exc:
            errors.append(repr(exc))
threads = [threading.Thread(target=make) for _ in range(writers)] + \\
    [threading.Thread(target=observe) for _ in range(writers)] + \\
    [threading.Thread(target=scrape), threading.Thread(target=snapshot), threading.Thread(target=snapshot)]
for t in threads: t.start()
time.sleep(seconds)
stop.set()
for t in threads: t.join()
result = {"errors": errors[:3], "error_count": len(errors), "bad": bad[:3], "bad_count": len(bad)}
"""


class ThreadTests(unittest.TestCase):
    def setUp(self):
        kill_agent_processes()

    def test_no_lost_updates(self):
        threads, per_thread = RNG.randint(4, 8), RNG.randint(1500, 2500)
        result = run(COUNTS_SNIPPET, [threads, per_thread], switch=SWITCH)
        n = threads * per_thread
        self.assertEqual(result["total"], float(n), "a counter lost increments")
        self.assertEqual(result["level"], float(2 * n), "a gauge lost changes")
        expected = {}
        for t in range(threads):
            for i in range(per_thread):
                key = str((i * 7 + t) % 5)
                expected[key] = expected.get(key, 0) + 2.0
        self.assertEqual(result["by_key"], [list(item) for item in sorted(expected.items())], "labelled children lost increments")

    def test_one_child_per_label_values(self):
        threads, rounds, keys = 8, 40, 25
        result = run(CHILDREN_SNIPPET, [threads, rounds, keys], switch=SWITCH)
        self.assertEqual(result["children"], rounds * keys, "the same label values made several children")
        self.assertEqual(result["values"], [float(threads)], "increments went to children that were replaced")

    def test_scrapes_under_load(self):
        result = run(SCRAPE_SNIPPET, [RNG.uniform(4, 6), 3], switch=SWITCH)
        self.assertEqual(result["error_count"], 0, f"collect() or expose() failed: {result['errors']}")
        self.assertEqual(result["bad_count"], 0,
                         f"histogram snapshots that do not add up (sum, count, bucket): {result['bad']}")


# --- reward ------------------------------------------------------------------------------

GROUPS = {"format": FormatTests, "histogram": HistogramTests, "threads": ThreadTests}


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
