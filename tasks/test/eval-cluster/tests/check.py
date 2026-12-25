# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for eval-cluster, one unittest group per milestone.

The code under /app belongs to the agent, so it never runs inside this process: the job and the
snippets that call its functions run as uid 1000 in child processes (one per rank), and everything
owned by that uid is killed between tests and before the reward is written. Inputs are random on
every run; the expected values come from the single-process reference in this file. The first four
groups call one module each, with inputs made here, so they do not depend on each other; the job
group runs the whole command.
"""

import json
import math
import os
import random
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

APP = Path(os.environ.get("APP_DIR", "/app"))
REWARD_FILE = Path(os.environ.get("REWARD_FILE", "/logs/verifier/reward.json"))
AGENT_UID = 1000
SEED = int(os.environ.get("CHECK_SEED") or int.from_bytes(os.urandom(4), "big"))   # rerun one: CHECK_SEED=
RNG = random.Random(SEED)
BOUNDS = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]


# --- reference ---------------------------------------------------------------------------


def ref_score(features):
    z = -0.2 + math.fsum(w * float(x) for w, x in zip((0.8, -1.3, 0.45, 2.1), features))
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    e = math.exp(z)
    return e / (1.0 + e)


def is_number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def ref_parse(line):
    try:
        r = json.loads(line)
    except ValueError:
        return None
    if not isinstance(r, dict):
        return None
    if not (isinstance(r.get("id"), str) and r["id"]):
        return None
    v = r.get("version")
    if not (isinstance(v, int) and not isinstance(v, bool) and v >= 0):
        return None
    f = r.get("features")
    if not (isinstance(f, list) and len(f) == 4 and all(is_number(x) for x in f)):
        return None
    if type(r.get("label")) is not int or r["label"] not in (0, 1):
        return None
    return {"id": r["id"], "version": v, "features": [float(x) for x in f], "label": r["label"]}


def ref_read(text, index):
    records, malformed = [], 0
    for n, line in enumerate(text.split("\n")):
        if not line.strip():
            continue
        r = ref_parse(line)
        if r is None:
            malformed += 1
        else:
            records.append({**r, "pos": [index, n]})
    return records, malformed


def ref_winners(records):
    best = {}
    for r in records:
        k = (r["version"], tuple(r["pos"]))
        if r["id"] not in best or k > best[r["id"]][0]:
            best[r["id"]] = (k, r)
    return [r for _, r in best.values()]


def ref_auc(scores, labels):
    pos = [s for s, y in zip(scores, labels) if y == 1]
    neg = [s for s, y in zip(scores, labels) if y == 0]
    if not pos or not neg:
        return None
    twice = sum(2 * (p > q) + (p == q) for p in pos for q in neg)
    return twice / (2 * len(pos) * len(neg))


def ref_metrics(scores, labels):
    n = len(scores)
    losses = [-math.log(min(max(s, 1e-12), 1 - 1e-12)) if y == 1 else -math.log(1 - min(max(s, 1e-12), 1 - 1e-12))
              for s, y in zip(scores, labels)]
    ordered = sorted(scores)
    return {"records": n, "positives": sum(labels),
            "log_loss": math.fsum(losses) / n if n else None,
            "accuracy": sum((s >= 0.5) == (y == 1) for s, y in zip(scores, labels)) / n if n else None,
            "auc": ref_auc(scores, labels),
            "quantiles": {k: ordered[math.ceil(q * n) - 1] if n else None
                          for k, q in (("p50", 0.5), ("p90", 0.9), ("p99", 0.99))}}


def ref_prom(per_rank, scores):
    out = ["# HELP evalx_lines_total Input lines by rank and outcome.", "# TYPE evalx_lines_total counter"]
    for rank, (valid, malformed) in enumerate(per_rank):
        out += [f'evalx_lines_total{{rank="{rank}",outcome="valid"}} {valid}',
                f'evalx_lines_total{{rank="{rank}",outcome="malformed"}} {malformed}']
    out += ["# HELP evalx_records Unique records evaluated.", "# TYPE evalx_records gauge", f"evalx_records {len(scores)}",
            "# HELP evalx_score Scores of the unique records.", "# TYPE evalx_score histogram"]
    out += [f'evalx_score_bucket{{le="{b}"}} {sum(s <= b for s in scores)}' for b in BOUNDS]
    out += [f'evalx_score_bucket{{le="+Inf"}} {len(scores)}', f"evalx_score_sum {math.fsum(scores)!r}",
            f"evalx_score_count {len(scores)}"]
    return "".join(line + "\n" for line in out)


def ref_job(shard_texts, world):
    """(report, metrics.prom) of the whole job; shard_texts in the order of the sorted shard names."""
    per_rank, records = [[0, 0] for _ in range(world)], []
    for index, text in enumerate(shard_texts):
        found, bad = ref_read(text, index)
        per_rank[index % world][0] += len(found)
        per_rank[index % world][1] += bad
        records += found
    winners = ref_winners(records)
    scores = [ref_score(r["features"]) for r in winners]
    report = {"lines_valid": len(records), "lines_malformed": sum(m for _, m in per_rank),
              "duplicates": len(records) - len(winners), **ref_metrics(scores, [r["label"] for r in winners])}
    return report, ref_prom(per_rank, scores)


# --- inputs ------------------------------------------------------------------------------

BROKEN = ['{"id": "a1", "version": 1', "not json", "[1, 2, 3]", "null", '"text"',
          '{"id": "", "version": 1, "features": [0, 0, 0, 0], "label": 1}',
          '{"id": 7, "version": 1, "features": [0, 0, 0, 0], "label": 1}',
          '{"id": "a2", "version": -1, "features": [0, 0, 0, 0], "label": 1}',
          '{"id": "a3", "version": 1.0, "features": [0, 0, 0, 0], "label": 1}',
          '{"id": "a4", "version": true, "features": [0, 0, 0, 0], "label": 1}',
          '{"id": "a5", "version": "2", "features": [0, 0, 0, 0], "label": 1}',
          '{"id": "a6", "version": 1, "features": [0, 0, 0], "label": 1}',
          '{"id": "a7", "version": 1, "features": [0, 0, 0, 0, 0], "label": 0}',
          '{"id": "a8", "version": 1, "features": [0, NaN, 0, 0], "label": 0}',
          '{"id": "a9", "version": 1, "features": [0, 0, Infinity, 0], "label": 0}',
          '{"id": "b1", "version": 1, "features": [0, 0, 0, -Infinity], "label": 1}',
          '{"id": "b2", "version": 1, "features": [1e400, 0, 0, 0], "label": 1}',
          '{"id": "b3", "version": 1, "features": [true, 0, 0, 0], "label": 1}',
          '{"id": "b4", "version": 1, "features": ["1", 0, 0, 0], "label": 1}',
          '{"id": "b5", "version": 1, "features": "0000", "label": 1}',
          '{"id": "b6", "version": 1, "features": [0, 0, 0, 0], "label": 2}',
          '{"id": "b7", "version": 1, "features": [0, 0, 0, 0], "label": "1"}',
          '{"id": "b8", "version": 1, "features": [0, 0, 0, 0], "label": true}',
          '{"id": "b9", "version": 1, "features": [0, 0, 0, 0], "label": 1.0}',
          '{"id": "c1", "version": 1, "features": [0, 0, 0, 0]}', '{"version": 1, "features": [0, 0, 0, 0], "label": 1}']
FINE = ['{"id": "f1", "version": 0, "features": [1, -2, 3.5, 0], "label": 0}',
        '{"label": 1, "features": [0.25, 1e-3, -7, 12345678901234567890], "version": 99999999999, "id": "f2", "extra": {"x": [1]}}',
        '  {"id": "f3", "version": 3, "features": [0, 0, 0, 0], "label": 1, "note": null}  ',
        '{"id": "é ü", "version": 1, "features": [1, 1, 1, 1], "label": 0}\r']


def random_record_line(ids):
    features = [round(RNG.gauss(0, 1.3), RNG.choice([1, 2, 4])) for _ in range(4)]
    return json.dumps({"id": RNG.choice(ids), "version": RNG.randint(0, 3), "features": features,
                       "label": RNG.randint(0, 1)})


def random_shard_text(ids, lines):
    out = []
    for _ in range(lines):
        roll = RNG.random()
        if roll < 0.1:
            out.append(RNG.choice(BROKEN + ["", "   ", "\t"]))
        elif roll < 0.13:
            out.append(RNG.choice(FINE))
        else:
            out.append(random_record_line(ids))
    return "\n".join(out) + ("\n" if out and RNG.random() < 0.6 else "")


def make_shards(directory, count, ids):
    directory.mkdir(parents=True)
    texts = [random_shard_text(ids, RNG.choice([0, RNG.randint(1, 15), RNG.randint(20, 90)])) for _ in range(count)]
    for index, text in enumerate(texts):
        (directory / f"part-{index:04d}.jsonl").write_text(text, encoding="utf-8")
    (directory / "README.txt").write_text('{"id": "not a shard", "version": 9, "features": [0, 0, 0, 0], "label": 1}\n')
    for p in [directory, *directory.iterdir()]:
        p.chmod(0o755 if p.is_dir() else 0o644)
    return texts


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


def agent_env():
    return {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8",
            "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONWARNINGS": "ignore",
            "OMP_NUM_THREADS": "1", "PYTHONPATH": str(APP), "GLOO_SOCKET_IFNAME": "lo"}


def agent_popen(command, **options):
    return subprocess.Popen(command, cwd=APP, user=AGENT_UID, group=AGENT_UID, extra_groups=[],
                            start_new_session=True, env=agent_env(), **options)


# One rank of a snippet: argv = rank, world, init file; the request comes as JSON on stdin. The
# snippet sets `result`, which every rank prints as JSON on a copy of stdout. Everything else that
# writes to stdout, Python or C++ (some gloo versions print "[Gloo] Rank 0 is connected ..."), goes
# to stderr instead.
RANK_RUNNER = """
import datetime, json, os, sys
rank, world, init_file = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
request = json.loads(sys.stdin.read())
replies = os.fdopen(os.dup(1), "w")
os.dup2(2, 1)
sys.stdout = sys.stderr
import torch
import torch.distributed as dist
torch.set_num_threads(1)
if world:
    dist.init_process_group("gloo", init_method="file://" + init_file, rank=rank, world_size=world,
                            timeout=datetime.timedelta(seconds=30))
space = {"args": request["args"], "rank": rank, "world": world}
exec(request["code"], space)
replies.write(json.dumps(space.get("result")))
replies.flush()
if world:
    # Leave together: a rank that exits while another is still in its last collective makes that
    # one fail, and without destroy_process_group some torch versions abort at exit.
    import pathlib, time
    here = pathlib.Path(init_file).parent
    (here / f"done-{rank}").touch()
    deadline = time.monotonic() + 30
    while len(list(here.glob("done-*"))) < world and time.monotonic() < deadline:
        time.sleep(0.01)
    dist.destroy_process_group()
"""


def run_ranks(code, args, world, timeout=120):
    """Every rank's `result` of `code` run in `world` ranks (0: one process without a group)."""
    init = Path(tempfile.mkdtemp(prefix="evalx-init-"))
    os.chown(init, AGENT_UID, AGENT_UID)
    request = json.dumps({"code": code, "args": args})
    procs = []
    try:
        for rank in range(max(world, 1)):
            proc = agent_popen(["python3", "-c", RANK_RUNNER, str(rank), str(world), str(init / "init")],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            proc.stdin.write(request)
            proc.stdin.close()
            procs.append(proc)
        deadline = time.monotonic() + timeout
        while any(p.poll() is None for p in procs):
            if time.monotonic() > deadline:
                raise AssertionError(f"the ranks hung (more than {timeout} s)")
            time.sleep(0.01)
        outputs = [(p.stdout.read(), p.stderr.read()) for p in procs]
        codes = [p.returncode for p in procs]
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
        kill_agent_processes()
        for p in procs:
            p.wait()
            p.stdout.close()
            p.stderr.close()
        shutil.rmtree(init, ignore_errors=True)
    if any(codes):
        errors = ["\n".join(line for line in err.splitlines() if not line.startswith("[Gloo]"))[-2000:]
                  for _, err in outputs]
        raise AssertionError(f"a rank failed (exit codes {codes}):\n" + "\n".join(e for e in errors if e))
    return [json.loads(out) for out, _ in outputs]


class Scratch(unittest.TestCase):
    """A fresh directory that uid 1000 may write to, and no leftovers from other tests."""

    def setUp(self):
        kill_agent_processes()
        self.workdir = Path(tempfile.mkdtemp(prefix="evalx-check-"))
        self.addCleanup(shutil.rmtree, self.workdir, ignore_errors=True)
        self.addCleanup(kill_agent_processes)
        self.workdir.chmod(0o755)

    def out_dir(self, name):
        out = self.workdir / name
        out.mkdir()
        os.chown(out, AGENT_UID, AGENT_UID)
        return out

    def assert_number(self, actual, expected, what):
        if expected is None or actual is None:
            self.assertEqual(actual, expected, what)
        else:
            self.assertTrue(isinstance(actual, (int, float)) and math.isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-15),
                            f"{what}: {actual!r}, expected {expected!r}")

    def assert_report(self, actual, expected, where):
        self.assertIsInstance(actual, dict, where)
        self.assertEqual(sorted(actual), sorted(expected), f"{where}: wrong keys")
        for key in ("lines_valid", "lines_malformed", "duplicates", "records", "positives"):
            if key in expected:
                self.assertEqual(actual[key], expected[key], f"{where}: {key}")
        for key in ("log_loss", "accuracy", "auc"):
            self.assert_number(actual[key], expected[key], f"{where}: {key}")
        self.assertEqual(sorted(actual["quantiles"]), ["p50", "p90", "p99"], f"{where}: quantile keys")
        for key, value in expected["quantiles"].items():
            self.assert_number(actual["quantiles"][key], value, f"{where}: quantile {key}")


# --- milestone 1: ingest -----------------------------------------------------------------


class IngestTests(Scratch):
    def test_assign(self):
        cases = [(n, w) for n in (0, 1, 2, 3, 5, 8, 13) for w in (1, 2, 3, 4)]
        code = """
from evalx import ingest
result = [[[str(s) for s in ingest.assign([f"s{i}" for i in range(n)], r, w)] for r in range(w)] for n, w in args]
"""
        for (n, w), got in zip(cases, run_ranks(code, cases, 0)[0]):
            self.assertEqual(got, [[f"s{i}" for i in range(n) if i % w == r] for r in range(w)],
                             f"{n} shards over {w} ranks")

    def test_parse(self):
        lines = BROKEN + FINE + [random_record_line(["x", "y"]) for _ in range(20)]
        got = run_ranks("from evalx import ingest\nresult = [ingest.parse(line) for line in args]", lines, 0)[0]
        for line, actual in zip(lines, got):
            expected = ref_parse(line)
            if expected is None:
                self.assertIsNone(actual, f"malformed, but parsed: {line!r}")
            else:
                self.assertIsInstance(actual, dict, f"valid, but rejected: {line!r}")
                self.assertEqual({k: actual.get(k) for k in expected}, expected, f"wrong record for {line!r}")

    def test_read_shard(self):
        shards = self.workdir / "shards"
        texts = make_shards(shards, 6, ["p", "q", "r"])
        texts.append("\n\n  \n" + FINE[0])                 # no newline at the end
        (shards / "part-0006.jsonl").write_text(texts[-1])
        (shards / "part-0006.jsonl").chmod(0o644)
        code = """
from evalx import ingest
result = []
for index, path in enumerate(args):
    records, malformed = ingest.read_shard(path, index)
    result.append([[{k: r.get(k) for k in ("id", "version", "features", "label", "pos")} for r in records], malformed])
"""
        paths = [str(shards / f"part-{i:04d}.jsonl") for i in range(len(texts))]
        for index, ((records, malformed), text) in enumerate(zip(run_ranks(code, paths, 0)[0], texts)):
            want, want_bad = ref_read(text, index)
            self.assertEqual(malformed, want_bad, f"shard {index}: malformed lines")
            self.assertEqual(records, want, f"shard {index}: records (with pos)")


# --- milestone 2: dedup ------------------------------------------------------------------

DEDUP_SNIPPET = """
from evalx import dedup
records = args[rank]
winners, duplicates = dedup.global_dedup([dict(r) for r in records])
result = [sorted(r["pos"] for r in winners), duplicates]
"""


class DedupTests(Scratch):
    def check(self, per_rank):
        world = len(per_rank)
        results = run_ranks(DEDUP_SNIPPET, per_rank, world)
        everything = [r for part in per_rank for r in part]
        winners = ref_winners(everything)
        expected_dups = len(everything) - len(winners)
        winning = {tuple(r["pos"]) for r in winners}
        for rank, (positions, duplicates) in enumerate(results):
            self.assertEqual(duplicates, expected_dups, f"rank {rank}: duplicates over all ranks")
            mine = sorted(r["pos"] for r in per_rank[rank] if tuple(r["pos"]) in winning)
            self.assertEqual(positions, mine, f"rank {rank}: the winners among its own records")

    def random_split(self, world, ids, count):
        records = []
        for n in range(count):
            records.append({"id": RNG.choice(ids), "version": RNG.choice([0, 1, 1, 2, 2, 2, 10]),
                            "features": [0.0, 0.0, 0.0, 0.0], "label": 0, "pos": [RNG.randint(0, 9), n]})
        per_rank = [[] for _ in range(world)]
        for r in records:
            per_rank[r["pos"][0] % world].append(r)
        return per_rank

    def test_random_duplicates(self):
        for world in (2, 3, 4):
            self.check(self.random_split(world, [f"id{n}" for n in range(RNG.randint(3, 30))], RNG.randint(40, 160)))

    def test_ties_and_versions(self):
        # same version: the latest position wins, whichever rank holds it; a higher version beats a later one
        per_rank = [
            [{"id": "t", "version": 4, "features": [0] * 4, "label": 0, "pos": [0, 5]},
             {"id": "u", "version": 9, "features": [0] * 4, "label": 0, "pos": [2, 0]},
             {"id": "t", "version": 4, "features": [0] * 4, "label": 0, "pos": [2, 1]}],
            [{"id": "t", "version": 4, "features": [0] * 4, "label": 0, "pos": [1, 99]},
             {"id": "u", "version": 10, "features": [0] * 4, "label": 0, "pos": [1, 0]},
             {"id": "v", "version": 0, "features": [0] * 4, "label": 0, "pos": [1, 3]}],
            [],
        ]
        self.check(per_rank)

    def test_single_rank_and_empty(self):
        self.check(self.random_split(1, ["a", "b"], 30))
        self.check([[], []])


# --- milestone 3: reduce -----------------------------------------------------------------

REDUCE_SNIPPET = """
from evalx import reduce
scores, labels = args[rank]
result = reduce.global_metrics(list(scores), list(labels))
"""


class ReduceTests(Scratch):
    def check(self, per_rank):
        results = run_ranks(REDUCE_SNIPPET, per_rank, len(per_rank))
        scores = [s for part, _ in per_rank for s in part]
        labels = [y for _, part in per_rank for y in part]
        expected = ref_metrics(scores, labels)
        for rank, got in enumerate(results):
            self.assert_report(got, expected, f"rank {rank}")

    def random_part(self, size):
        pool = [0.0, 1.0, 0.5, 1e-15, 1 - 1e-15]
        scores = [RNG.choice(pool) if RNG.random() < 0.1 else round(RNG.random(), RNG.choice([1, 2, 6])) for _ in range(size)]
        labels = [int(RNG.random() < 0.3 + 0.5 * s) for s in scores]
        return [scores, labels]

    def test_uneven_ranks(self):
        for world in (2, 3, 4):
            sizes = [RNG.choice([0, 1, RNG.randint(2, 30), RNG.randint(60, 200)]) for _ in range(world)]
            sizes[RNG.randrange(world)] = RNG.randint(50, 120)
            self.check([self.random_part(n) for n in sizes])

    def test_one_rank(self):
        self.check([self.random_part(RNG.randint(1, 50))])

    def test_no_records_and_one_class(self):
        self.check([[[], []], [[], []]])
        self.check([[[0.2, 0.7], [1, 1]], [[], []], [[0.9], [1]]])


# --- milestone 4: telemetry --------------------------------------------------------------

TELEMETRY_SNIPPET = """
from evalx import telemetry
valid, malformed, scores = args["ranks"][rank]
telemetry.write(args["out"], valid, malformed, list(scores))
result = None
"""


class TelemetryTests(Scratch):
    def check(self, per_rank):
        out = self.out_dir(f"t{RNG.randrange(10**9)}")
        run_ranks(TELEMETRY_SNIPPET, {"out": str(out), "ranks": per_rank}, len(per_rank))
        scores = [s for _, _, part in per_rank for s in part]
        expected = ref_prom([(v, m) for v, m, _ in per_rank], scores)
        self.assertTrue((out / "metrics.prom").is_file(), "no metrics.prom")
        actual = (out / "metrics.prom").read_text()
        self.assertEqual(actual.splitlines(), expected.splitlines(), "metrics.prom differs")
        self.assertEqual(actual, expected, "metrics.prom: every line ends with a line break")

    def random_rank(self):
        scores = [RNG.choice(BOUNDS + [0.0, 1.0]) if RNG.random() < 0.2 else RNG.random()
                  for _ in range(RNG.choice([0, RNG.randint(1, 40)]))]
        return [RNG.randint(len(scores), len(scores) + 30), RNG.randint(0, 5), scores]

    def test_random_ranks(self):
        for world in (2, 3, 4):
            self.check([self.random_rank() for _ in range(world)])

    def test_one_rank_and_nothing(self):
        self.check([self.random_rank()])
        self.check([[0, 0, []], [3, 1, []]])


# --- milestone 5: job --------------------------------------------------------------------


class JobTests(Scratch):
    def run_job(self, shards, out, world, timeout=240):
        proc = agent_popen(["python3", "-m", "evalx", "run", "--world", str(world), "--shards", str(shards),
                            "--out", str(out)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            log, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise AssertionError(f"the job with {world} ranks hung") from None
        return proc.returncode, log

    def check_outputs(self, out, texts, world):
        report, prom = ref_job(texts, world)
        self.assertTrue((out / "report.json").is_file(), f"{world} ranks: no report.json")
        self.assert_report(json.loads((out / "report.json").read_text()), report, f"report.json, {world} ranks")
        self.assertEqual((out / "metrics.prom").read_text(), prom, f"metrics.prom, {world} ranks")

    def test_every_world_size(self):
        texts = make_shards(self.workdir / "shards", RNG.randint(4, 9), [f"r{n}" for n in range(RNG.randint(20, 60))])
        for world in (1, 2, 3, 4):
            out = self.out_dir(f"w{world}")
            code, log = self.run_job(self.workdir / "shards", out, world)
            self.assertEqual(code, 0, f"the job with {world} ranks failed:\n{log[-2000:]}")
            self.check_outputs(out, texts, world)

    def test_more_ranks_than_shards(self):
        texts = make_shards(self.workdir / "few", 2, ["a", "b", "c"])
        out = self.out_dir("few-out")
        code, log = self.run_job(self.workdir / "few", out, 4)
        self.assertEqual(code, 0, f"the job failed:\n{log[-2000:]}")
        self.check_outputs(out, texts, 4)

    def test_unreadable_shard(self):
        shards = self.workdir / "broken"
        texts = make_shards(shards, 5, [f"r{n}" for n in range(30)])
        out = self.out_dir("broken-out")
        code, log = self.run_job(shards, out, 3)
        self.assertEqual(code, 0, f"the job failed before anything was broken:\n{log[-2000:]}")
        self.check_outputs(out, texts, 3)
        for victim in (RNG.randrange(5), 0):
            (shards / f"part-{victim:04d}.jsonl").chmod(0o000)          # uid 1000 cannot read it
            started = time.monotonic()
            code, log = self.run_job(shards, out, 3, timeout=180)
            self.assertNotEqual(code, 0, f"shard {victim} could not be read, but the job exited with 0")
            self.assertFalse((out / "report.json").exists(), "a failed job left a report.json (maybe the old one)")
            self.assertFalse((out / "metrics.prom").exists(), "a failed job left a metrics.prom (maybe the old one)")
            time.sleep(1)
            self.assertEqual(agent_pids(), [], "ranks are still running after the job exited")
            self.assertLess(time.monotonic() - started, 150, "the failed job took too long to stop")
            (shards / f"part-{victim:04d}.jsonl").chmod(0o644)


# --- reward ------------------------------------------------------------------------------

GROUPS = {"ingest": IngestTests, "dedup": DedupTests, "reduce": ReduceTests, "telemetry": TelemetryTests,
          "job": JobTests}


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
