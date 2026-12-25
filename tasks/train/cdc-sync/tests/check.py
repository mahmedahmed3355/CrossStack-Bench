# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for cdc-sync, one unittest group per milestone.

The code under /app belongs to the agent, so it never runs inside this process: every check is a
snippet that runs as uid 1000 in a child process and hands back JSON, or leaves a SQLite file that
this process reads. Everything owned by uid 1000 is killed between tests and before the reward is
written. The expected replicas and counts come from the reference in this file. To kill the sync at
every point that matters, the snippets wrap store.connect (the only way into the database, by the
document) so that the process dies right before or right after its n-th commit.
"""

import json
import os
import random
import signal
import sqlite3
import subprocess
import tempfile
import shutil
import time
import unittest
from pathlib import Path

APP = Path(os.environ.get("APP_DIR", "/app"))
REWARD_FILE = Path(os.environ.get("REWARD_FILE", "/logs/verifier/reward.json"))
AGENT_UID = 1000
SEED = int(os.environ.get("CHECK_SEED") or int.from_bytes(os.urandom(4), "big"))   # rerun one: CHECK_SEED=
RNG = random.Random(SEED)
COUNTS = ("inserted", "updated", "deleted", "skipped")


# --- reference ---------------------------------------------------------------------------


class Replica:
    def __init__(self):
        self.rows, self.tombs = {}, {}            # key -> (row, lsn); key -> lsn
        self.stats = dict.fromkeys(COUNTS, 0)

    def latest(self, key):
        known = [x for x in (self.rows.get(key, (None, None))[1], self.tombs.get(key)) if x is not None]
        return max(known) if known else None

    def apply(self, batch):
        counts = dict.fromkeys(COUNTS, 0)
        for e in sorted(batch, key=lambda e: e["lsn"]):
            latest = self.latest(e["key"])
            if latest is not None and e["lsn"] <= latest:
                counts["skipped"] += 1
            elif e["op"] == "delete":
                self.rows.pop(e["key"], None)
                self.tombs[e["key"]] = max(self.tombs.get(e["key"], e["lsn"]), e["lsn"])
                counts["deleted"] += 1
            else:
                self.rows[e["key"]] = (e["row"], e["lsn"])
                counts["inserted" if e["op"] == "insert" else "updated"] += 1
        return counts

    def sync(self, events, batch_size):
        for i in range(0, len(events), batch_size):
            for name, n in self.apply(events[i:i + batch_size]).items():
                self.stats[name] += n

    def state(self):
        return {"rows": {k: [r, lsn] for k, (r, lsn) in sorted(self.rows.items())},
                "tombstones": dict(sorted(self.tombs.items())), "stats": self.stats}


def read_db(path):
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = {k: [json.loads(d), lsn] for k, d, lsn in conn.execute("SELECT key, data, lsn FROM rows ORDER BY key")}
        tombs = dict(conn.execute("SELECT key, lsn FROM tombstones ORDER BY key"))
        stats = {name: dict(conn.execute("SELECT name, value FROM stats")).get(name) for name in COUNTS}
    finally:
        conn.close()
    return {"rows": rows, "tombstones": tombs, "stats": stats}


def random_events(count, keys, deletes=True, start_lsn=0):
    """The source's changes in LSN order, then delivered at least once and a little out of order."""
    events, lsn = [], start_lsn
    for _ in range(count):
        lsn += RNG.randint(1, 3)
        key = RNG.choice(keys)
        op = RNG.choices(["insert", "update", "delete"], [3, 5, 2 if deletes else 0])[0]
        event = {"lsn": lsn, "table": "users", "op": op, "key": key}
        if op != "delete":
            event["row"] = {"name": key, "plan": RNG.choice(["free", "pro"]), "seats": RNG.randint(1, 99), "n": lsn}
        events.append(event)
    delivered = []
    for i, event in enumerate(events):
        delivered.append(event)
        if RNG.random() < 0.15:
            delivered.append(RNG.choice(events[max(0, i - 25):i + 1]))
    for i in range(0, len(delivered), 7):
        window = delivered[i:i + 7]
        RNG.shuffle(window)
        delivered[i:i + 7] = window
    return delivered, lsn


# --- the child process -------------------------------------------------------------------

RUNNER = """
import json, sys
request = json.loads(sys.stdin.read())
replies = sys.stdout
sys.stdout = sys.stderr
space = {"args": request["args"]}
exec(request["code"], space)
replies.write(json.dumps(space.get("result")))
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


def run(code, args=None, timeout=120, allow_exit=()):
    """(exit code, result) of the snippet run as uid 1000 with the replica code under /app."""
    request = json.dumps({"code": code, "args": args})
    try:
        proc = subprocess.run(
            ["python3", "-c", RUNNER], input=request, capture_output=True, text=True, timeout=timeout,
            cwd=APP, user=AGENT_UID, group=AGENT_UID, extra_groups=[], start_new_session=True,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8",
                 "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(APP)},
        )
    except subprocess.TimeoutExpired:
        raise AssertionError(f"the replica code hung (more than {timeout} s)") from None
    finally:
        kill_agent_processes()
    if proc.returncode != 0 and proc.returncode not in allow_exit:
        raise AssertionError(f"the child process failed ({proc.returncode}):\n" + proc.stderr[-3000:])
    return proc.returncode, (json.loads(proc.stdout) if proc.returncode == 0 else None)


class Scratch(unittest.TestCase):
    def setUp(self):
        kill_agent_processes()
        self.workdir = Path(tempfile.mkdtemp(prefix="cdc-check-"))
        self.addCleanup(shutil.rmtree, self.workdir, ignore_errors=True)
        self.addCleanup(kill_agent_processes)
        os.chown(self.workdir, AGENT_UID, AGENT_UID)

    def write_segments(self, source, segments, partial=""):
        """segments: lists of events; partial: a last line still being written (no line break)."""
        source.mkdir(exist_ok=True)
        os.chown(source, AGENT_UID, AGENT_UID)
        for n, events in enumerate(segments):
            text = "".join(json.dumps(e) + "\n" for e in events)
            if n == len(segments) - 1:
                text += partial
            (source / f"segment-{n:05d}.jsonl").write_text(text)


# --- milestone 1: ordering ---------------------------------------------------------------

BATCHES_SNIPPET = """
from cdc import store
from cdc.apply import apply_events
conn = store.connect(args["db"])
counts = []
for batch in args["batches"]:
    counts.append(apply_events(conn, batch))
    conn.commit()
rows = {k: [json.loads(d), lsn] for k, d, lsn in conn.execute("SELECT key, data, lsn FROM rows ORDER BY key")}
result = {"counts": counts, "rows": rows}
"""


class OrderingTests(Scratch):
    def check(self, batches):
        db = self.workdir / f"r-{RNG.randrange(10**9)}.db"
        got = run("import json\n" + BATCHES_SNIPPET, {"db": str(db), "batches": batches})[1]
        ref = Replica()
        for i, (batch, counts) in enumerate(zip(batches, got["counts"])):
            self.assertEqual({k: counts.get(k) for k in COUNTS}, ref.apply(batch), f"counts of batch {i}")
        self.assertEqual(got["rows"], ref.state()["rows"], "the replica's rows")

    def test_random_stream(self):
        for _ in range(3):
            events, _ = random_events(RNG.randint(80, 160), [f"u{n}" for n in range(RNG.randint(3, 15))], deletes=False)
            size = RNG.choice([3, 7, 20])
            self.check([events[i:i + size] for i in range(0, len(events), size)])

    def test_order_inside_a_batch(self):
        a3 = {"lsn": 3, "table": "users", "op": "insert", "key": "a", "row": {"v": 3}}
        a5 = {"lsn": 5, "table": "users", "op": "update", "key": "a", "row": {"v": 5}}
        b7 = {"lsn": 7, "table": "users", "op": "insert", "key": "b", "row": {"v": 7}}
        c9 = {"lsn": 9, "table": "users", "op": "update", "key": "c", "row": {"v": 9}}
        self.check([[a5, a3, b7, b7], [a3, c9, b7], [dict(c9, lsn=8, row={"v": 8}), dict(a5, lsn=6, row={"v": 6})]])

    def test_never_commits(self):
        got = run("""
from cdc import store
from cdc.apply import apply_events
conn = store.connect(args)
apply_events(conn, [{"lsn": 1, "table": "users", "op": "insert", "key": "x", "row": {"v": 1}}])
conn.rollback()
result = conn.execute("SELECT count(*) FROM rows").fetchone()[0]
""", str(self.workdir / "r.db"))[1]
        self.assertEqual(got, 0, "apply_events must leave the commit to its caller")


# --- milestone 2: deletes ----------------------------------------------------------------


class DeletesTests(Scratch):
    def test_tombstones(self):
        got = run("""
from cdc import store, tombstones
conn = store.connect(args)
store.put_row(conn, "a", {"v": 1}, 5)
out = {"none": tombstones.latest_lsn(conn, "nobody")}
tombstones.delete(conn, "a", 10)
out["after delete"] = [store.get_row(conn, "a"), tombstones.latest_lsn(conn, "a")]
tombstones.delete(conn, "ghost", 4)
out["unknown key"] = tombstones.latest_lsn(conn, "ghost")
store.put_row(conn, "a", {"v": 2}, 20)
out["back again"] = tombstones.latest_lsn(conn, "a")
store.put_row(conn, "b", {"v": 3}, 30)
tombstones.delete(conn, "b", 31)
store.put_row(conn, "c", {"v": 4}, 12)
out["row only"] = tombstones.latest_lsn(conn, "c")
conn.commit()
out["table"] = sorted(map(list, conn.execute("SELECT key, lsn FROM tombstones")))
result = out
""", str(self.workdir / "r.db"))[1]
        self.assertIsNone(got["none"])
        self.assertEqual(got["after delete"], [None, 10], "a delete removes the row and is remembered with its LSN")
        self.assertEqual(got["unknown key"], 4, "a delete of a key without a row is remembered too")
        self.assertEqual(got["back again"], 20, "latest_lsn is the higher of row and tombstone")
        self.assertEqual(got["row only"], 12)
        self.assertEqual(got["table"], [["a", 10], ["b", 31], ["ghost", 4]], "tombstones are kept in the tombstones table")

    def test_late_changes_after_a_delete(self):
        got = run("""
from cdc import store, tombstones
conn = store.connect(args)
store.put_row(conn, "k", {"v": 1}, 10)
tombstones.delete(conn, "k", 15)
result = [tombstones.latest_lsn(conn, "k"), store.get_row(conn, "k")]
""", str(self.workdir / "r.db"))[1]
        self.assertEqual(got, [15, None], "after a delete at 15, a change with LSN 12 must look old")

    def test_compact(self):
        for watermark in (RNG.randint(1, 100), 50, 51):
            lsns = {f"k{n}": RNG.randint(1, 100) for n in range(30)}
            lsns.update({"edge": 50})
            got = run("""
from cdc import store, tombstones
conn = store.connect(args["db"])
for key, lsn in args["lsns"].items():
    tombstones.delete(conn, key, lsn)
removed = tombstones.compact(conn, args["watermark"])
conn.commit()
result = [removed, sorted(k for (k,) in conn.execute("SELECT key FROM tombstones"))]
""", {"db": str(self.workdir / f"c{watermark}-{RNG.random()}.db"), "lsns": lsns, "watermark": watermark})[1]
            kept = sorted(k for k, lsn in lsns.items() if lsn >= watermark)
            self.assertEqual(got, [len(lsns) - len(kept), kept], f"compact({watermark}) forgets exactly the tombstones below it")


# --- milestone 3: checkpoint -------------------------------------------------------------

# store.connect wrapped: the process dies right before (or right after) its n-th commit, the way a
# kill -9 or a power cut would leave it.
SYNC_SNIPPET = """
import os
from cdc import store
real_connect = store.connect
kill_at, mode, commits = args["kill"], args["mode"], [0]

class Dying:
    def __init__(self, conn):
        self._conn = conn
    def __getattr__(self, name):
        return getattr(self._conn, name)
    def _commit_point(self, do):
        commits[0] += 1
        if commits[0] == kill_at and mode == "before":
            os._exit(9)
        out = do()
        if commits[0] == kill_at and mode == "after":
            os._exit(9)
        return out
    def commit(self):
        return self._commit_point(self._conn.commit)
    def execute(self, sql, *rest):
        if isinstance(sql, str) and sql.strip().upper().startswith(("COMMIT", "END")):
            return self._commit_point(lambda: self._conn.execute(sql, *rest))
        return self._conn.execute(sql, *rest)
    def __enter__(self):
        self._conn.__enter__()
        return self
    def __exit__(self, kind, value, tb):
        if kind is None:
            self.commit()
            return False
        return self._conn.__exit__(kind, value, tb)

store.connect = lambda path: Dying(real_connect(path))

# The checkpoint group checks batching and checkpoints only: apply_events is replaced by this
# reference, so the result does not depend on the ordering and deletes milestones.
def reference_apply(conn, events):
    counts = {"inserted": 0, "updated": 0, "deleted": 0, "skipped": 0}
    for e in sorted(events, key=lambda e: e["lsn"]):
        row = store.get_row(conn, e["key"])
        tomb = conn.execute("SELECT lsn FROM tombstones WHERE key = ?", (e["key"],)).fetchone()
        known = [x for x in (row[1] if row else None, tomb[0] if tomb else None) if x is not None]
        if known and e["lsn"] <= max(known):
            counts["skipped"] += 1
        elif e["op"] == "delete":
            store.remove_row(conn, e["key"])
            conn.execute("INSERT INTO tombstones (key, lsn) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET lsn = max(lsn, excluded.lsn)",
                         (e["key"], e["lsn"]))
            counts["deleted"] += 1
        else:
            store.put_row(conn, e["key"], e["row"], e["lsn"])
            counts["inserted" if e["op"] == "insert" else "updated"] += 1
    return counts

import cdc.apply
cdc.apply.apply_events = reference_apply
from cdc import sync
if hasattr(sync, "apply_events"):
    sync.apply_events = reference_apply
result = sync.run(args["source"], args["db"], args["batch"])
"""


class CheckpointTests(Scratch):
    def sync(self, source, db, batch, kill=0, mode="after"):
        code, read = run(SYNC_SNIPPET, {"source": str(source), "db": str(db), "batch": batch, "kill": kill, "mode": mode},
                         allow_exit=(9,))
        return code, read

    def test_killed_at_every_commit(self):
        for mode in ("after", "before"):
            events, _ = random_events(RNG.randint(90, 140), [f"u{n}" for n in range(12)])
            batch = RNG.choice([4, 6, 9])
            source, db = self.workdir / f"src-{mode}", self.workdir / f"replica-{mode}.db"
            cut = RNG.randint(1, len(events) - 1)
            self.write_segments(source, [events[:cut], events[cut:]])
            kills = 0
            while True:
                code, _ = self.sync(source, db, batch, kill=RNG.randint(1, 3), mode=mode)
                if code == 0:
                    break
                kills += 1
                self.assertLess(kills, 120, "the sync never finished: it does not keep its progress")
            ref = Replica()
            ref.sync(events, batch)
            self.assertGreater(kills, 3)
            self.assertEqual(read_db(db), ref.state(), f"killed {kills} times {mode} a commit: the replica or stats differ")

    def test_following_the_stream(self):
        events, lsn = random_events(120, [f"u{n}" for n in range(10)])
        more, _ = random_events(60, [f"u{n}" for n in range(10)], start_lsn=lsn)
        source, db, batch = self.workdir / "src", self.workdir / "replica.db", 8
        ref = Replica()
        # run 1: two segments, and a line still being written at the end
        partial = json.dumps(more[0])
        self.write_segments(source, [events[:70], events[70:]], partial=partial[:20])
        _, read = self.sync(source, db, batch)
        self.assertEqual(read, len(events), "a line without its line break is not read yet")
        ref.sync(events, batch)
        self.assertEqual(read_db(db), ref.state(), "first run")
        # run 2: the line is complete, the segment grows, and a new segment appears
        self.write_segments(source, [events[:70], events[70:] + more[:25], more[25:]])  # more[0] completes the partial line
        _, read = self.sync(source, db, batch)
        self.assertEqual(read, len(more), "a later run reads only what is new")
        ref.sync(more, batch)
        self.assertEqual(read_db(db), ref.state(), "second run")
        # run 3: nothing new
        _, read = self.sync(source, db, batch)
        self.assertEqual(read, 0)
        self.assertEqual(read_db(db), ref.state(), "a run with nothing new must change nothing")


# --- reward ------------------------------------------------------------------------------

GROUPS = {"ordering": OrderingTests, "deletes": DeletesTests, "checkpoint": CheckpointTests}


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
