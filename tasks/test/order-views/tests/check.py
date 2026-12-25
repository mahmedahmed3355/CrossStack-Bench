# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for order-views, one unittest group per milestone.

The code under /app belongs to the agent, so it never runs inside this process: every check is a
snippet that runs as uid 1000 in a child process and hands back JSON. Everything owned by uid 1000
is killed between tests and before the reward is written. Each group tests its own part: the cache
and token groups give it stand-ins for the view and the cache, and the service group replaces the
view, the cache and tokens.read with the reference parts below, so the groups do not depend on each
other. Expected totals come from a recomputation from scratch in this file.
"""

import json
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


# --- reference ---------------------------------------------------------------------------


def totals_from_scratch(latest):
    """latest: order_id -> (lsn, row or None). Returns customer -> totals over active orders."""
    out = {}
    for _, row in latest.values():
        if row is None or row["status"] == "cancelled":
            continue
        t = out.setdefault(row["customer"], {"orders": 0, "amount_cents": 0, "last_order_ms": None})
        t["orders"] += 1
        t["amount_cents"] += row["amount_cents"]
        t["last_order_ms"] = max(t["last_order_ms"] or 0, row["created_ms"])
    return out


EMPTY = {"orders": 0, "amount_cents": 0, "last_order_ms": None}


class RefView:
    """What CustomerTotals must do, without the threads."""

    def __init__(self):
        self.latest, self.applied_lsn = {}, 0

    def apply(self, events, through):
        affected = set()
        for e in sorted(events, key=lambda e: e["lsn"]):
            last, old = self.latest.get(e["order_id"], (None, None))
            if last is not None and e["lsn"] <= last:
                continue
            new = e["row"] if e["op"] == "upsert" else None
            for row in (old, new):
                if row is not None:
                    affected.add(row["customer"])
            self.latest[e["order_id"]] = (e["lsn"], new)
        self.applied_lsn = max(self.applied_lsn, through)
        return affected

    def get(self, customer):
        return totals_from_scratch(self.latest).get(customer, dict(EMPTY))


def random_changes(count, customers, orders, start_lsn=0):
    """The source's changes in LSN order."""
    events, lsn = [], start_lsn
    for _ in range(count):
        lsn += RNG.randint(1, 3)
        order = RNG.choice(orders)
        if RNG.random() < 0.15:
            events.append({"lsn": lsn, "op": "delete", "order_id": order})
        else:
            events.append({"lsn": lsn, "op": "upsert", "order_id": order, "row": {
                "customer": RNG.choice(customers), "amount_cents": RNG.randint(100, 50000),
                "status": RNG.choice(["open", "open", "paid", "cancelled"]),
                "created_ms": 1767225600000 + RNG.randint(0, 10**9)}})
    return events


def deliveries(events):
    """[(batch, through_lsn)]: at least once, out of order, and through_lsn = the LSN up to which every change
    has been delivered so far."""
    delivered = []
    for i, e in enumerate(events):
        delivered.append(e)
        if RNG.random() < 0.2:
            delivered.append(RNG.choice(events[max(0, i - 15):i + 1]))
    for i in range(0, len(delivered), 6):
        window = delivered[i:i + 6]
        RNG.shuffle(window)
        delivered[i:i + 6] = window
    batches, seen, position = [], set(), 0
    while position < len(delivered):
        size = RNG.randint(1, 9)
        batch = delivered[position:position + size]
        position += size
        seen.update(e["lsn"] for e in batch)
        through = 0
        for e in events:
            if e["lsn"] not in seen:
                break
            through = e["lsn"]
        batches.append((batch, through))
    return batches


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

# A random 5% of the calls made inside views/ pause for a moment while other threads run, so an
# unguarded read-then-write with a call in between loses updates on every Python version.
YIELD = r'''
import os as _os, random as _random, threading as _threading, time as _time
import views as _views
_LIBRARY = _os.path.dirname(_os.path.abspath(_views.__file__))
def _give_way(frame, event, arg):
    if event in ("call", "c_call") and frame.f_code.co_filename.startswith(_LIBRARY) and _random.random() < 0.05:
        _time.sleep(0.00002)
_threading.setprofile(_give_way)
'''

CLOCK = """
import threading, time
from views import clock
NOW = [1000.0]
clock.now = lambda: NOW[0]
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


def run(code, args=None, timeout=120, threads=False):
    """The snippet's `result`, computed with the code under /app in a process of uid 1000."""
    request = json.dumps({"code": (YIELD if threads else "") + CLOCK + code, "args": args})
    try:
        proc = subprocess.run(
            ["python3", "-c", RUNNER], input=request, capture_output=True, text=True, timeout=timeout,
            cwd=APP, user=AGENT_UID, group=AGENT_UID, extra_groups=[], start_new_session=True,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8",
                 "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(APP)},
        )
    except subprocess.TimeoutExpired:
        raise AssertionError(f"the code hung (more than {timeout} s)") from None
    finally:
        kill_agent_processes()
    if proc.returncode != 0:
        raise AssertionError("the child process failed:\n" + proc.stderr[-3000:])
    return json.loads(proc.stdout)


class Checks(unittest.TestCase):
    def setUp(self):
        kill_agent_processes()


# --- milestone 1: aggregate --------------------------------------------------------------

VIEW_SNIPPET = """
from views.aggregate import CustomerTotals
view = CustomerTotals()
customers = args["customers"]
result = []
for batch, through in args["batches"]:
    affected = view.apply_batch([dict(e) for e in batch], through)
    result.append({"affected": sorted(affected), "applied": view.applied_lsn,
                   "totals": {c: view.get(c) for c in customers}})
"""


class AggregateTests(Checks):
    def check(self, customers, batches):
        got = run(VIEW_SNIPPET, {"customers": customers, "batches": batches})
        ref = RefView()
        for i, ((batch, through), step) in enumerate(zip(batches, got)):
            affected = ref.apply(batch, through)
            where = f"after batch {i} (through {through})"
            self.assertEqual(step["totals"], {c: ref.get(c) for c in customers}, f"{where}: totals")
            self.assertEqual(step["affected"], sorted(affected), f"{where}: the customers returned")
            self.assertEqual(step["applied"], ref.applied_lsn, f"{where}: applied_lsn")

    def test_random_streams(self):
        for _ in range(4):
            customers = [f"c{n}" for n in range(RNG.randint(2, 6))]
            events = random_changes(RNG.randint(60, 150), customers, [f"o{n}" for n in range(RNG.randint(3, 25))])
            self.check(customers + ["nobody"], deliveries(events))

    def test_moves_cancels_and_late_changes(self):
        row = lambda c, cents, status="open", t=10: {"customer": c, "amount_cents": cents, "status": status, "created_ms": t}
        batches = [
            ([{"lsn": 2, "op": "upsert", "order_id": "a", "row": row("c1", 100, t=50)},
              {"lsn": 1, "op": "upsert", "order_id": "b", "row": row("c1", 7, t=90)}], 2),
            ([{"lsn": 4, "op": "upsert", "order_id": "b", "row": row("c2", 7, t=90)}], 3),           # b moves to c2
            ([{"lsn": 3, "op": "upsert", "order_id": "b", "row": row("c1", 9, t=99)}], 4),           # late: ignored
            ([{"lsn": 6, "op": "upsert", "order_id": "a", "row": row("c1", 100, "cancelled", 50)}], 6),
            ([{"lsn": 7, "op": "delete", "order_id": "b"}, {"lsn": 5, "op": "upsert", "order_id": "b", "row": row("c2", 1)}], 5),
            ([{"lsn": 7, "op": "delete", "order_id": "b"}], 7),                                      # again
            ([{"lsn": 8, "op": "upsert", "order_id": "b", "row": row("c3", 3, t=5)}], 8),
        ]
        self.check(["c1", "c2", "c3"], batches)


# --- milestone 2: cache ------------------------------------------------------------------


class CacheTests(Checks):
    def test_freshness_and_eviction(self):
        got = run("""
from views.cache import ReadCache
loads = []
def loader(key):
    def load():
        loads.append(key)
        return key + "@" + str(len(loads))
    return load
c = ReadCache(capacity=2, ttl=10)
out = [c.get("a", loader("a"))]
NOW[0] += 9.75
out.append(c.get("a", loader("a")))
NOW[0] += 0.25
out.append(c.get("a", loader("a")))                         # 10 s old: stale
c.get("b", loader("b")); c.get("a", loader("a")); c.get("c", loader("c"))   # b is least recently used
out += [c.get("a", loader("a")), c.get("b", loader("b"))]
result = {"values": out, "loads": loads, "stats": c.stats()}
""")
        self.assertEqual(got["values"][:3], ["a@1", "a@1", "a@2"], "fresh while younger than ttl, then loaded again")
        self.assertEqual(got["loads"], ["a", "a", "b", "c", "b"], "the least recently used entry is evicted")
        self.assertEqual(got["stats"], {"hits": 3, "misses": 5})

    def test_invalidation_during_a_load(self):
        got = run("""
from views.cache import ReadCache
result = {}
for how in ("invalidate", "clear"):
    c = ReadCache(capacity=10, ttl=100)
    started, release, loads, out = threading.Event(), threading.Event(), [], {}
    def slow():
        loads.append("slow")
        started.set()
        release.wait(5)
        return "old value"
    reader = threading.Thread(target=lambda: out.__setitem__("reader", c.get("k", slow)))
    reader.start()
    started.wait(5)
    c.invalidate("k") if how == "invalidate" else c.clear()
    release.set()
    reader.join(5)
    out["next"] = c.get("k", lambda: loads.append("fresh") or "new value")
    out["loads"] = loads
    # invalidating one key leaves the loads of other keys alone
    started.clear(); release.clear()
    other = threading.Thread(target=lambda: c.get("x", slow))
    other.start(); started.wait(5); c.invalidate("k"); release.set(); other.join(5)
    out["other"] = c.get("x", lambda: "loaded again")
    result[how] = out
""")
        for how in ("invalidate", "clear"):
            out = got[how]
            self.assertEqual(out["reader"], "old value", f"{how}: the load's own caller still gets its value")
            self.assertEqual(out["next"], "new value", f"a value loaded before {how}() was stored after it")
            self.assertEqual(out["other"], "old value", f"{how}('k') must not stop other keys from being stored")

    def test_counts_and_races_under_load(self):
        got = run("""
from views.cache import ReadCache
c = ReadCache(capacity=50, ttl=1000)
version = {}
lock = threading.Lock()
stale = []
def work(n):
    rng = __import__("random").Random(n)
    for i in range(300):
        key = rng.randrange(20)
        if rng.random() < 0.2:
            with lock:
                version[key] = version.get(key, 0) + 1
            c.invalidate(key)
        else:
            seen = c.get(key, lambda: version.get(key, 0))
threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
for t in threads: t.start()
for t in threads: t.join()
gets = 8 * 300
final = {k: c.get(k, lambda k=k: version.get(k, 0)) for k in range(20)}
result = {"stats": c.stats(), "stale": [k for k, v in final.items() if v != version.get(k, 0)]}
""", threads=True)
        self.assertEqual(got["stale"], [], "values loaded before an invalidation were stored after it")
        stats = got["stats"]
        self.assertGreater(stats["hits"] + stats["misses"], 0)


# --- milestone 3: tokens -----------------------------------------------------------------

TOKENS_PRELUDE = """
from views import tokens

class FakeCache:
    def __init__(self):
        self.entries, self.keys = {}, []
    def get(self, key, load):
        self.keys.append(key)
        if key not in self.entries:
            self.entries[key] = load()
        return self.entries[key]
    def invalidate(self, key):
        self.entries.pop(key, None)

class FakeView:
    def __init__(self, lsn):
        self.applied_lsn = lsn
    def get(self, customer):
        return {"orders": 1, "amount_cents": self.applied_lsn, "last_order_ms": 7}
"""


class TokensTests(Checks):
    def test_waits_for_the_lsn(self):
        got = run(TOKENS_PRELUDE + """
view, cache = FakeView(5), FakeCache()
def later():
    time.sleep(0.25)
    view.applied_lsn = 12
threading.Thread(target=later).start()
started = time.monotonic()
answer = tokens.read(view, cache, "c1", min_lsn=10, timeout=3)
result = {"answer": answer, "waited": time.monotonic() - started, "keys": [list(k) for k in cache.keys]}
""")
        self.assertEqual(got["answer"], {"customer": "c1", "lsn": 12, "orders": 1, "amount_cents": 12, "last_order_ms": 7})
        self.assertGreater(got["waited"], 0.2, "the read did not wait for the view")
        self.assertEqual(got["keys"][0], ["totals", "c1"], "reads go through cache.get(('totals', customer), load)")

    def test_gives_up_after_the_timeout(self):
        got = run(TOKENS_PRELUDE + """
started = time.monotonic()
try:
    tokens.read(FakeView(3), FakeCache(), "c1", min_lsn=4, timeout=0.3)
    result = ["no error", 0]
except tokens.StaleRead:
    result = ["StaleRead", time.monotonic() - started]
""")
        self.assertEqual(got[0], "StaleRead")
        self.assertGreater(got[1], 0.25, "StaleRead came before the timeout")
        self.assertLess(got[1], 2.0, "StaleRead came long after the timeout")

    def test_old_cache_entries(self):
        got = run(TOKENS_PRELUDE + """
view, cache = FakeView(3), FakeCache()
first = tokens.read(view, cache, "c1")
view.applied_lsn = 8
result = [first, tokens.read(view, cache, "c1"), tokens.read(view, cache, "c1", min_lsn=8), tokens.read(view, cache, "c1")]
""")
        lsns = [r["lsn"] for r in got]
        self.assertEqual(lsns, [3, 3, 8, 8], "a cached LSN below min_lsn must be loaded again (an older one is fine without min_lsn)")
        self.assertTrue(all(r["amount_cents"] == r["lsn"] for r in got))

    def test_lsn_read_before_the_totals(self):
        got = run(TOKENS_PRELUDE + """
class MovingView(FakeView):
    def get(self, customer):
        totals = {"orders": 1, "amount_cents": self.applied_lsn, "last_order_ms": 7}
        self.applied_lsn += 1                    # a batch lands right after the totals were read
        return totals
result = tokens.read(MovingView(20), FakeCache(), "c9", min_lsn=20)
""")
        self.assertEqual(got["lsn"], got["amount_cents"],
                         "the LSN recorded with the totals must be read before them (it claimed newer data than it has)")


# --- milestone 4: service ----------------------------------------------------------------

# Reference parts the service is built from in this group: its own logic is all that is checked.
REFERENCE_PARTS = """
from views import aggregate, cache, tokens

class RefTotals:
    def __init__(self):
        self.lock, self.latest, self.applied_lsn = threading.Lock(), {}, 0
    def apply_batch(self, events, through):
        affected = set()
        with self.lock:
            for e in sorted(events, key=lambda e: e["lsn"]):
                last, old = self.latest.get(e["order_id"], (None, None))
                if last is not None and e["lsn"] <= last:
                    continue
                new = e.get("row") if e["op"] == "upsert" else None
                for row in (old, new):
                    if row is not None:
                        affected.add(row["customer"])
                self.latest[e["order_id"]] = (e["lsn"], new)
            self.applied_lsn = max(self.applied_lsn, through)
        return affected
    def get(self, customer):
        with self.lock:
            rows = [r for _, r in self.latest.values() if r and r["status"] != "cancelled" and r["customer"] == customer]
        return {"orders": len(rows), "amount_cents": sum(r["amount_cents"] for r in rows),
                "last_order_ms": max((r["created_ms"] for r in rows), default=None)}

class RefCache:
    def __init__(self, capacity=1000, ttl=30.0):
        self.lock, self.entries, self.gen, self.hits, self.misses = threading.Lock(), {}, {}, 0, 0
    def get(self, key, load):
        with self.lock:
            if key in self.entries:
                self.hits += 1
                return self.entries[key]
            self.misses += 1
            ticket = self.gen.get(key, 0)
        value = load()
        with self.lock:
            if self.gen.get(key, 0) == ticket:
                self.entries[key] = value
        return value
    def invalidate(self, key):
        with self.lock:
            self.entries.pop(key, None)
            self.gen[key] = self.gen.get(key, 0) + 1
    def clear(self):
        with self.lock:
            for key in list(self.entries):
                self.invalidate(key)
    def stats(self):
        with self.lock:
            return {"hits": self.hits, "misses": self.misses}

class RefStale(Exception):
    pass

def ref_read(view, cache, customer, min_lsn=0, timeout=1.0):
    deadline = time.monotonic() + timeout
    while view.applied_lsn < min_lsn:
        if time.monotonic() >= deadline:
            raise RefStale(min_lsn)
        time.sleep(0.002)
    def load():
        lsn = view.applied_lsn
        return {"lsn": lsn, "totals": view.get(customer)}
    entry = cache.get(("totals", customer), load)
    while entry["lsn"] < min_lsn:
        cache.invalidate(("totals", customer))
        entry = cache.get(("totals", customer), load)
    return {"customer": customer, "lsn": entry["lsn"], **entry["totals"]}

aggregate.CustomerTotals, cache.ReadCache, tokens.read, tokens.StaleRead = RefTotals, RefCache, ref_read, RefStale
from views.service import Service
"""


def ref_metrics(applied, seen, hits, misses, ok, stale):
    lines = ["# HELP views_applied_lsn LSN the view has applied through.", "# TYPE views_applied_lsn gauge",
             f"views_applied_lsn {applied}",
             "# HELP views_lag Changes seen but not applied yet, in LSN.", "# TYPE views_lag gauge",
             f"views_lag {max(0, seen - applied)}",
             "# HELP views_cache_total Cache lookups by result.", "# TYPE views_cache_total counter",
             f'views_cache_total{{result="hit"}} {hits}', f'views_cache_total{{result="miss"}} {misses}',
             "# HELP views_reads_total Reads by outcome.", "# TYPE views_reads_total counter",
             f'views_reads_total{{outcome="ok"}} {ok}', f'views_reads_total{{outcome="stale"}} {stale}']
    return "".join(line + "\n" for line in lines)


class ServiceTests(Checks):
    def test_every_read_sees_the_last_batch(self):
        customers = [f"c{n}" for n in range(5)]
        events = random_changes(150, customers, [f"o{n}" for n in range(12)])
        batches = deliveries(events)
        got = run(REFERENCE_PARTS + """
service = Service()
customers, out = args["customers"], []
for batch, through in args["batches"]:
    service.ingest([dict(e) for e in batch], through)
    out.append({c: service.read(c) for c in customers})
    out.append({c: service.read(c, min_lsn=through) for c in customers})
result = out
""", {"customers": customers, "batches": batches})
        ref = RefView()
        for i, (batch, through) in enumerate(batches):
            ref.apply(batch, through)
            for c in customers:
                for answer in (got[2 * i][c], got[2 * i + 1][c]):
                    self.assertEqual({k: answer[k] for k in ("orders", "amount_cents", "last_order_ms")}, ref.get(c),
                                     f"after batch {i}, a read of {c} did not see it (was its cache entry invalidated?)")
                self.assertGreaterEqual(got[2 * i + 1][c]["lsn"], through, "a read with min_lsn got an older LSN")

    def test_moved_and_deleted_orders(self):
        got = run(REFERENCE_PARTS + """
service = Service()
row = lambda c, cents: {"customer": c, "amount_cents": cents, "status": "open", "created_ms": 1}
service.ingest([{"lsn": 1, "op": "upsert", "order_id": "a", "row": row("c1", 10)}], 1)
before = [service.read("c1")["amount_cents"], service.read("c2")["amount_cents"]]
service.ingest([{"lsn": 2, "op": "upsert", "order_id": "a", "row": row("c2", 10)}], 2)
moved = [service.read("c1")["amount_cents"], service.read("c2")["amount_cents"]]
service.ingest([{"lsn": 3, "op": "delete", "order_id": "a"}], 3)
deleted = [service.read("c1")["amount_cents"], service.read("c2")["amount_cents"]]
result = [before, moved, deleted]
""")
        self.assertEqual(got, [[10, 0], [0, 10], [0, 0]], "invalidate every customer apply_batch returns (old owners too)")

    def test_metrics(self):
        got = run(REFERENCE_PARTS + """
service = Service()
row = {"customer": "c1", "amount_cents": 5, "status": "open", "created_ms": 1}
service.ingest([{"lsn": 3, "op": "upsert", "order_id": "a", "row": row}, {"lsn": 9, "op": "upsert", "order_id": "b", "row": row}], 4)
reads = [service.read("c1"), service.read("c1"), service.read("c2", min_lsn=4)]
try:
    service.read("c1", min_lsn=50, timeout=0.05)
    stale = "no error"
except Exception as exc:
    stale = type(exc).__name__
first = service.metrics()
service.ingest([], 12)
result = {"stale": stale, "first": first, "second": service.metrics(), "stats": service.cache.stats()}
""")
        self.assertEqual(got["stale"], "RefStale", "read must raise the StaleRead of tokens.read again")
        stats = got["stats"]
        self.assertEqual(got["first"], ref_metrics(4, 9, 1, 2, 3, 1), "metrics after the first batch")
        self.assertEqual(got["second"], ref_metrics(12, 12, stats["hits"], stats["misses"], 3, 1),
                         "metrics after a batch that caught up (lag never below 0)")

    def test_concurrent_ingests_and_reads(self):
        customers = [f"c{n}" for n in range(4)]
        events = random_changes(200, customers, [f"o{n}" for n in range(10)])
        got = run(REFERENCE_PARTS + """
service = Service()
events, customers = args["events"], args["customers"]
errors = []
def ingest(part):
    for i in range(0, len(part), 5):
        service.ingest([dict(e) for e in part[i:i + 5]], 0)
def reader():
    for _ in range(300):
        try:
            service.read(customers[_ % 4])
        except Exception as exc:
            errors.append(repr(exc))
threads = [threading.Thread(target=ingest, args=(events[n::3],)) for n in range(3)] + [threading.Thread(target=reader) for _ in range(3)]
for t in threads: t.start()
for t in threads: t.join()
service.ingest([], events[-1]["lsn"])
result = {"errors": errors[:3], "final": {c: service.read(c) for c in customers}, "metrics": service.metrics(),
          "stats": service.cache.stats()}
""", {"events": events, "customers": customers}, threads=True)
        self.assertEqual(got["errors"], [])
        ref = RefView()
        ref.apply(events, events[-1]["lsn"])
        for c in customers:
            self.assertEqual({k: got["final"][c][k] for k in ("orders", "amount_cents", "last_order_ms")}, ref.get(c),
                             f"{c} after concurrent ingests")
        last = events[-1]["lsn"]
        stats = got["stats"]
        self.assertEqual(got["metrics"], ref_metrics(last, last, stats["hits"], stats["misses"] - 0, 900 + 4, 0),
                         "reads or seen LSNs were lost under load")


# --- reward ------------------------------------------------------------------------------

GROUPS = {"aggregate": AggregateTests, "cache": CacheTests, "tokens": TokensTests, "service": ServiceTests}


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
