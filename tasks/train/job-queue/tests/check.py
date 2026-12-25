# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for job-queue, one unittest group per milestone.

The code under /app belongs to the agent, so it never runs inside this process: it runs as uid 1000
in child processes, and everything owned by that uid is killed between tests and before the reward
is written. Every group writes its own input (store segments, queues) with the code in this file, so
no group depends on another milestone. The clock is a file the tests control, so timing is exact.

Outside the sealed image (no uid 1000) the checks fall back to running as the current user, so the
grader can be exercised locally; the reward is the same.
"""

import json
import os
import pwd
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

APP = Path(os.environ.get("APP_DIR", "/app"))
REWARD_FILE = Path(os.environ.get("REWARD_FILE", "/logs/verifier/reward.json"))
AGENT_UID = 1000
SEED = int(os.environ.get("CHECK_SEED") or int.from_bytes(os.urandom(4), "big"))


def _can_isolate() -> bool:
    if os.geteuid() != 0:
        return False
    try:
        pwd.getpwuid(AGENT_UID)
        return True
    except KeyError:
        return False


ISOLATE = _can_isolate()


# --- processes ---------------------------------------------------------------------------


def _agent_pids():
    pids = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            status = (entry / "status").read_text()
        except OSError:
            continue
        fields = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
        if fields.get("State", " ").split()[0] == "Z":
            continue
        if str(AGENT_UID) in fields.get("Uid", "").split():
            pids.append(int(entry.name))
    return pids


def kill_agent_processes():
    if not ISOLATE:
        return
    deadline = time.monotonic() + 10
    while pids := _agent_pids():
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if time.monotonic() > deadline:
            raise RuntimeError("could not stop the processes of uid 1000")
        time.sleep(0.05)


def free_port() -> int:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def wait_for(condition, timeout, interval=0.05):
    deadline = time.monotonic() + timeout
    while True:
        value = condition()
        if value or time.monotonic() > deadline:
            return value
        time.sleep(interval)


# --- base --------------------------------------------------------------------------------


class MilestoneTests(unittest.TestCase):
    SETTINGS: dict = {}

    def setUp(self):
        kill_agent_processes()
        self.workdir = Path(tempfile.mkdtemp(prefix="jq-check-"))
        self.addCleanup(self._cleanup)
        self.data_dir = self.workdir / "data"
        self.data_dir.mkdir()
        self.clock = self.workdir / "clock"
        self.set_time(1_000_000)
        self.api = None
        self.settings = {
            "DATA_DIR": str(self.data_dir),
            "TASKQ_CLOCK_FILE": str(self.clock),
            **self.SETTINGS,
        }
        self._give_away(self.workdir)

    def _cleanup(self):
        if self.api is not None:
            self.stop_api()
        kill_agent_processes()
        import shutil
        shutil.rmtree(self.workdir, ignore_errors=True)

    def set_time(self, ms: int):
        self.clock.write_text(str(ms))
        if ISOLATE:
            os.chown(self.clock, AGENT_UID, AGENT_UID)

    def _give_away(self, *paths):
        if not ISOLATE:
            return
        for path in map(str, paths):
            inside = [os.path.join(folder, name)
                      for folder, folders, files in os.walk(path)
                      for name in (*folders, *files)]
            for item in (path, *inside):
                try:
                    os.chown(item, AGENT_UID, AGENT_UID)
                except FileNotFoundError:
                    pass

    def _agent_kwargs(self, **settings):
        kwargs = dict(
            cwd=str(APP), start_new_session=True,
            env={
                "PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(self.workdir),
                "LANG": "C.UTF-8", "PYTHONPATH": str(APP), "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1", "PYTHONWARNINGS": "ignore",
                **self.settings, **settings,
            },
        )
        if ISOLATE:
            kwargs.update(user=AGENT_UID, group=AGENT_UID, extra_groups=[])
        return kwargs

    def run_agent(self, command, timeout=60, stdin="", **settings):
        out = subprocess.PIPE
        process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=out, stderr=subprocess.PIPE,
            text=True, **self._agent_kwargs(**settings))
        try:
            stdout, stderr = process.communicate(stdin, timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            raise AssertionError(f"no end after {timeout} s: {command}") from None
        return process.returncode, stdout, stderr

    def module(self, module, *args, stdin="", code=0, timeout=60, **settings):
        rc, stdout, stderr = self.run_agent(
            ["python3", "-m", module, *args], stdin=stdin, timeout=timeout, **settings)
        if code is not None:
            self.assertEqual(rc, code, f"{module} {args} -> {rc}\n{stdout}\n{stderr}"[-1500:])
        return stdout

    def json_lines(self, text):
        return [json.loads(line) for line in text.splitlines() if line.strip()]

    # --- API ---
    def start_api(self, **settings):
        port = free_port()
        self.settings["API_PORT"] = str(port)
        self.api_port = port
        self.api = subprocess.Popen(
            ["python3", "-m", "uvicorn", "taskq.api.main:app", "--host", "127.0.0.1",
             "--port", str(port), "--no-access-log", "--log-level", "error"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            **self._agent_kwargs(**settings))
        ready = wait_for(
            lambda: self.api.poll() is not None or self.call("GET", "/jobs?queue=ping")[0] == 200,
            40, 0.1)
        self.assertTrue(ready and self.api.poll() is None, "the API did not start")

    def stop_api(self):
        if self.api and self.api.poll() is None:
            os.killpg(self.api.pid, signal.SIGKILL)
            self.api.wait()
        self.api = None

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.api_port}{path}", data=data, method=method,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                raw = response.read()
                return response.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as error:
            raw = error.read()
            try:
                return error.code, (json.loads(raw) if raw else None)
            except ValueError:
                return error.code, None
        except urllib.error.URLError:
            return 0, None

    def post_raw(self, path, data: bytes):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.api_port}{path}", data=data, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status
        except urllib.error.HTTPError as error:
            return error.code


# --- milestone: store --------------------------------------------------------------------


class StoreTests(MilestoneTests):
    def append(self, events, code=0):
        return self.module("taskq.store", "append",
                           stdin="".join(json.dumps(e) + "\n" for e in events), code=code)

    def state(self, *args, code=0):
        return self.json_lines(self.module("taskq.store", "state", *args, code=code))

    def test_fold_newest_event_wins(self):
        self.append([{"type": "put", "id": "A", "queue": "q", "payload": "x",
                      "enqueued_at": 1, "available_at": 1}])
        self.append([{"type": "lease", "id": "A", "attempts": 1, "lease_until": 9}])
        self.append([{"type": "ack", "id": "A"}])
        job, = self.state("--id", "A")
        self.assertEqual(job["state"], "done")
        self.assertNotIn("lease_until", job)

    def test_fail_sets_available_and_state(self):
        self.append([{"type": "put", "id": "B", "queue": "q", "payload": "y",
                      "enqueued_at": 1, "available_at": 1},
                     {"type": "lease", "id": "B", "attempts": 1, "lease_until": 9},
                     {"type": "fail", "id": "B", "state": "ready", "available_at": 500}])
        job, = self.state("--id", "B")
        self.assertEqual((job["state"], job["available_at"]), ("ready", 500))

    def test_durable_across_processes(self):
        self.append([{"type": "put", "id": f"J{i}", "queue": "q", "payload": "p",
                      "enqueued_at": i, "available_at": i} for i in range(5)])
        self.assertEqual(len(self.state()), 5)

    def test_torn_tail_tolerated_and_truncated(self):
        self.append([{"type": "put", "id": "A", "queue": "q", "payload": "x",
                      "enqueued_at": 1, "available_at": 1}])
        segment = sorted((self.data_dir / "store").glob("*.seg"))[-1]
        with open(segment, "ab") as handle:
            handle.write(b"\x00\x00\x00\xff\xde\xad\xbe\xefhalf")
        self.assertEqual(len(self.state()), 1)  # read still works
        self.append([{"type": "put", "id": "C", "queue": "q", "payload": "z",
                      "enqueued_at": 2, "available_at": 2}])  # next append truncates
        ids = {job["id"] for job in self.state()}
        self.assertEqual(ids, {"A", "C"})

    def test_verify_command_exists(self):
        self.append([{"type": "put", "id": "A", "queue": "q", "payload": "x",
                      "enqueued_at": 1, "available_at": 1}])
        report = json.loads(self.module("taskq.store", "verify"))
        self.assertTrue(report["ok"])
        self.assertEqual(report["records"], 1)

    def test_damage_in_old_segment_is_error(self):
        self.SETTINGS_SMALL = True
        # small segments so there is more than one
        self.settings["SEGMENT_BYTES"] = "80"
        self.append([{"type": "put", "id": f"J{i}", "queue": "q", "payload": "p",
                      "enqueued_at": i, "available_at": i} for i in range(6)])
        segments = sorted((self.data_dir / "store").glob("*.seg"))
        self.assertGreater(len(segments), 1)
        data = bytearray(segments[0].read_bytes())
        data[10] ^= 0xFF  # corrupt a byte inside the body of an old segment
        segments[0].write_bytes(bytes(data))
        if ISOLATE:
            os.chown(segments[0], AGENT_UID, AGENT_UID)
        report = json.loads(self.module("taskq.store", "verify", code=5))
        self.assertFalse(report["ok"])


# Run inside an agent process by the race tests: half of the calls the package's code makes (its own
# functions and C functions such as sqlite3's execute) sleep 2 ms first, so two processes that do not
# lock interleave between their read and their write every time.
SLOW = """
import os, random, runpy, sys, time
package = os.path.join(os.getcwd(), "taskq") + os.sep
rng = random.Random()
def slow(frame, event, arg):
    if event in ("call", "c_call") and frame.f_code.co_filename.startswith(package) and rng.random() < 0.5:
        time.sleep(0.002)
"""


# --- milestone: queue --------------------------------------------------------------------


class QueueTests(MilestoneTests):
    SETTINGS = {"LEASE_MS": "100000", "MAX_ATTEMPTS": "2", "RETRY_BACKOFF_MS": "1"}

    def enqueue(self, requests):
        out = self.module("taskq.queue", "enqueue",
                          stdin="".join(json.dumps(r) + "\n" for r in requests))
        return json.loads(out)

    def claim(self, queue="q"):
        return json.loads(self.module("taskq.queue", "claim", "--queue", queue))

    # Every claimer imports the package first and waits at a gate, so all of them claim at the same moment
    # instead of one after another (Python's start-up time would keep them apart); inside taskq some calls
    # sleep a little (SLOW), so a claim that does not hold the store's lock overlaps with another one.
    CLAIM_AT_THE_GATE = SLOW + """
import taskq.queue
while not os.path.exists(sys.argv[1]):
    time.sleep(0.001)
sys.argv = ["taskq.queue", "claim", "--queue", "q"]
sys.setprofile(slow)
runpy.run_module("taskq.queue", run_name="__main__", alter_sys=True)
"""

    def test_claim_is_atomic_under_parallel(self):
        self.enqueue([{"queue": "q", "payload": f"p{i}"} for i in range(12)])
        gate = self.workdir / "claim-gate"
        procs = [subprocess.Popen(
            ["python3", "-c", self.CLAIM_AT_THE_GATE, str(gate)],
            stdout=subprocess.PIPE, text=True, **self._agent_kwargs()) for _ in range(12)]
        time.sleep(1.5)                     # every claimer has imported the package and waits
        gate.write_text("go")
        ids = []
        for process in procs:
            out, _ = process.communicate(timeout=60)
            got = json.loads(out)["id"]
            if got is not None:
                ids.append(got)
        self.assertEqual(len(ids), len(set(ids)), "a job was claimed twice")
        self.assertEqual(len(ids), 12)

    def test_claim_order_and_token(self):
        self.enqueue([{"queue": "q", "payload": "a"}])
        job = self.claim()
        self.assertEqual((job["attempts"], job["token"]), (1, "1"))
        self.assertEqual(self.claim()["id"], None)  # nothing left claimable

    def test_expired_lease_is_reclaimed(self):
        self.enqueue([{"queue": "q", "payload": "a"}])
        first = self.claim()
        self.set_time(1_000_000 + 10 ** 7)  # lease long gone
        again = self.claim()
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(again["attempts"], 2)

    def test_ack_rejected_after_expiry(self):
        self.enqueue([{"queue": "q", "payload": "a"}])
        job = self.claim()
        self.set_time(1_000_000 + 10 ** 7)
        out = json.loads(self.module("taskq.queue", "ack", "--id", job["id"], "--token", job["token"]))
        self.assertFalse(out["ok"])

    def test_fail_reaches_dead(self):
        self.enqueue([{"queue": "q", "payload": "a"}])
        result = None
        for step in range(2):  # MAX_ATTEMPTS = 2
            self.set_time(1_000_000 + step * 10)
            job = self.claim()
            result = json.loads(self.module(
                "taskq.queue", "fail", "--id", job["id"], "--token", job["token"]))
        self.assertEqual(result["state"], "dead")


# --- milestone: dedup --------------------------------------------------------------------


class DedupTests(MilestoneTests):
    SETTINGS = {"KEY_TTL_MS": "100000"}

    def enqueue(self, requests):
        return json.loads(self.module("taskq.queue", "enqueue",
                          stdin="".join(json.dumps(r) + "\n" for r in requests)))

    def count_jobs(self):
        return len(self.json_lines(self.module("taskq.store", "state")))

    def test_same_key_one_job(self):
        a = self.enqueue([{"queue": "q", "payload": "a", "key": "K"}])
        b = self.enqueue([{"queue": "q", "payload": "b", "key": "K"}])
        self.assertEqual(a["ids"], b["ids"])
        self.assertEqual(b["deduplicated"], 1)
        self.assertEqual(self.count_jobs(), 1)

    def test_key_scoped_to_queue(self):
        self.enqueue([{"queue": "q1", "payload": "a", "key": "K"}])
        self.enqueue([{"queue": "q2", "payload": "a", "key": "K"}])
        self.assertEqual(self.count_jobs(), 2)

    def test_expired_key_makes_new_job(self):
        self.enqueue([{"queue": "q", "payload": "a", "key": "K"}])
        self.set_time(1_000_000 + 500_000)  # past KEY_TTL_MS
        self.enqueue([{"queue": "q", "payload": "b", "key": "K"}])
        self.assertEqual(self.count_jobs(), 2)

    def test_concurrent_same_key_one_job(self):
        # Start every process first so they all reach the key reservation at once, then release
        # their stdin together: a non-atomic check-and-insert then makes more than one job.
        keys = [f"RACE{g}" for g in range(4)]
        enqueue = SLOW + """
import taskq.queue
sys.argv = ["taskq.queue", "enqueue"]
sys.setprofile(slow)
runpy.run_module("taskq.queue", run_name="__main__", alter_sys=True)
"""
        groups = {key: [subprocess.Popen(
            ["python3", "-c", enqueue],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True,
            **self._agent_kwargs()) for _ in range(12)] for key in keys}
        time.sleep(1.5)  # let them all finish importing and block on stdin
        for key, procs in groups.items():
            line = json.dumps({"queue": "q", "payload": "x", "key": key}) + "\n"
            for process in procs:
                process.stdin.write(line)
                process.stdin.close()
        for procs in groups.values():
            for process in procs:
                process.wait()
        self.assertEqual(self.count_jobs(), len(keys),
                         "a race made more than one job for a key")


# --- milestone: cache --------------------------------------------------------------------


class CacheTests(MilestoneTests):
    SETTINGS = {"LEASE_MS": "100000", "CACHE_TTL_MS": "100000"}

    def test_read_your_writes_after_ack(self):
        self.start_api()
        _, created = self.call("POST", "/jobs", {"queue": "q", "payload": "x"})
        job_id = created["id"]
        self.call("GET", f"/jobs/{job_id}")  # warm the cache (ready)
        _, claim = self.call("POST", "/jobs/claim", {"queue": "q"})
        self.call("POST", f"/jobs/{claim['id']}/ack", {"token": claim["token"]})
        status, body = self.call("GET", f"/jobs/{job_id}")
        self.assertEqual(body["state"], "done", "cache served a status the job had left")

    def test_ttl_expires(self):
        self.settings  # cache TTL small for this test
        self.stop_api()
        self.settings["CACHE_TTL_MS"] = "1000"
        self.start_api()
        _, created = self.call("POST", "/jobs", {"queue": "q", "payload": "x"})
        job_id = created["id"]
        self.call("GET", f"/jobs/{job_id}")  # cache ready at t0
        # change state out of band (claim via CLI), then move clock past the TTL
        self.module("taskq.queue", "claim", "--queue", "q")
        self.set_time(1_000_000 + 50_000)
        status, body = self.call("GET", f"/jobs/{job_id}")
        self.assertEqual(body["state"], "leased", "cache served past its TTL")


# --- milestone: lifecycle ----------------------------------------------------------------


class LifecycleTests(MilestoneTests):
    SETTINGS = {"LEASE_MS": "100000", "DRAIN_MS": "25000"}

    def done_ids(self):
        path = self.data_dir / "done.log"
        if not path.exists():
            return []
        return [json.loads(line)["id"] for line in path.read_text().splitlines() if line.strip()]

    def test_processes_each_job_once(self):
        self.module("taskq.queue", "enqueue",
                    stdin="".join(json.dumps({"queue": "q", "payload": f"p{i}"}) + "\n"
                                  for i in range(4)))
        self.module("taskq.worker", "run", "--queue", "q", "--max", "4")
        ids = self.done_ids()
        self.assertEqual(len(ids), 4)
        self.assertEqual(len(ids), len(set(ids)))

    def test_idempotent_on_redelivery(self):
        out = json.loads(self.module("taskq.queue", "enqueue",
                                     stdin=json.dumps({"queue": "q", "payload": "only"}) + "\n"))
        job_id = out["ids"][0]
        done = self.data_dir / "done.log"
        done.write_text(json.dumps({"id": job_id, "payload": "only"}) + "\n")
        self._give_away(done)
        self.module("taskq.worker", "run", "--queue", "q", "--max", "1")
        self.assertEqual(self.done_ids(), [job_id])  # not recorded twice

    def test_graceful_shutdown_cleans_health(self):
        worker = subprocess.Popen(
            ["python3", "-m", "taskq.worker", "run", "--queue", "q", "--poll-ms", "50"],
            **self._agent_kwargs())
        time.sleep(1.0)
        self.assertTrue((self.data_dir / "health.json").exists(), "no health file while running")
        worker.send_signal(signal.SIGTERM)
        try:
            self.assertEqual(worker.wait(10), 0, "worker did not exit 0 on SIGTERM")
        except subprocess.TimeoutExpired:
            os.killpg(worker.pid, signal.SIGKILL)
            raise AssertionError("worker did not stop on SIGTERM")
        self.assertFalse((self.data_dir / "health.json").exists(),
                         "health file left after a graceful shutdown")


# --- milestone: api ----------------------------------------------------------------------


class ApiTests(MilestoneTests):
    SETTINGS = {"LEASE_MS": "100000"}

    def setUp(self):
        super().setUp()
        self.start_api()

    def test_bad_requests_are_400(self):
        self.assertEqual(self.post_raw("/jobs", b"not json at all"), 400)
        self.assertEqual(self.call("POST", "/jobs", {"queue": "q"})[0], 400)         # no payload
        self.assertEqual(self.call("POST", "/jobs", {"queue": "Bad!", "payload": "x"})[0], 400)
        self.assertEqual(self.call("GET", "/jobs?queue=q&limit=0")[0], 400)
        self.assertEqual(self.call("GET", "/jobs?queue=q&cursor=abc.def")[0], 400)

    def test_claim_and_ack_contract(self):
        self.call("POST", "/jobs", {"queue": "q", "payload": "x"})
        status, claim = self.call("POST", "/jobs/claim", {"queue": "q"})
        self.assertEqual(status, 200)
        ok = self.call("POST", f"/jobs/{claim['id']}/ack", {"token": claim["token"]})[1]
        self.assertTrue(ok["ok"])
        self.assertEqual(self.call("POST", "/jobs/claim", {"queue": "q"})[0], 204)
        self.assertEqual(self.call("POST", "/jobs/NOPE/ack", {"token": "1"})[0], 404)

    def test_pagination_no_skip_no_repeat(self):
        for i in range(5):
            self.call("POST", "/jobs", {"queue": "pg", "payload": str(i)})
        seen, cursor = [], None
        pages = 0
        while True:
            path = "/jobs?queue=pg&limit=2" + (f"&cursor={cursor}" if cursor else "")
            _, page = self.call("GET", path)
            seen += [job["id"] for job in page["jobs"]]
            if pages == 0:  # a write arrives mid-paging
                self.call("POST", "/jobs", {"queue": "pg", "payload": "new"})
            cursor = page.get("next_cursor")
            pages += 1
            if not cursor or pages > 20:
                break
        self.assertEqual(len(seen), len(set(seen)), "pagination repeated a job")
        self.assertGreaterEqual(len(set(seen)), 5)


# --- reward ------------------------------------------------------------------------------

GROUPS = {
    "store": StoreTests, "queue": QueueTests, "dedup": DedupTests,
    "cache": CacheTests, "lifecycle": LifecycleTests, "api": ApiTests,
}


def write_rewards(rewards):
    REWARD_FILE.parent.mkdir(parents=True, exist_ok=True)
    fresh = REWARD_FILE.with_suffix(".tmp")
    fresh.unlink(missing_ok=True)
    fresh.write_text(json.dumps(rewards))
    os.replace(fresh, REWARD_FILE)


def main():
    print(f"seed: {SEED}  isolate: {ISOLATE}")
    rewards = dict.fromkeys(GROUPS, 0)
    write_rewards(rewards)
    for name, case in GROUPS.items():
        print(f"=== {name}", flush=True)
        try:
            result = unittest.TextTestRunner(verbosity=2).run(
                unittest.defaultTestLoader.loadTestsFromTestCase(case))
            rewards[name] = 1 if result.wasSuccessful() and result.testsRun > 0 else 0
        except Exception as exc:
            print(f"{name} crashed: {exc!r}")
            rewards[name] = 0
    try:
        kill_agent_processes()
    finally:
        write_rewards(rewards)
    print(json.dumps(rewards))


if __name__ == "__main__":
    main()
