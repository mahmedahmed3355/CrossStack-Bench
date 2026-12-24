# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for service-launcher, one unittest group per milestone.

The scripts under /app belong to the agent, so they only run as uid 1000, and everything owned by that
uid is killed between tests and before the reward is written. The tests look at /proc themselves: which
processes exist, what they run, their groups, and who listens on the port. They never believe a pid file.

The service proves that it is the real one with a token that is made here for every test, and with the
same token the tests can make it load slowly, ignore signals or crash. The groups do not depend on each
other: the shutdown and supervision groups wait for the service by themselves.
"""

import glob
import hashlib
import hmac
import http.client
import json
import os
import random
import re
import secrets
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

APP = Path("/app")
REWARD_FILE = Path("/logs/verifier/reward.json")
AGENT_UID = 1000
SEED = os.environ.get("FORGE_SEED", "0")
RNG = random.Random(f"check-{SEED}")
SERVER = ["python3", "/app/service/server.py"]
SHA256 = {
    "server.py": "673d3c951fd1cdc789fbb94ebaf38ddc781ba098e8b0ee1e77b4acf815d937d3",
    "worker.py": "e2730e6af14d1e96d24e3713204390ddcd3568bedfa46f4a2f515e5005f7a709",
}


# --- processes ---------------------------------------------------------------------------


class Process:
    """What /proc says about a process of uid 1000. Raises OSError if it is gone."""

    def __init__(self, pid):
        folder = Path(f"/proc/{pid}")
        fields = (folder / "stat").read_text().rsplit(")", 1)[1].split()
        self.pid = int(pid)
        self.state, self.parent, self.group = fields[0], int(fields[1]), int(fields[2])
        self.command = (folder / "cmdline").read_bytes().decode(errors="replace").split("\0")[:-1]

    def __repr__(self):
        return f"{self.pid}: {' '.join(self.command)}"


def agent_processes():
    """All living processes of uid 1000; zombies do not count."""
    found = []
    for entry in os.listdir("/proc"):
        if entry.isdecimal():
            try:
                uids = re.search(r"^Uid:(.*)", Path(f"/proc/{entry}/status").read_text(), re.M)[1].split()
                process = Process(entry)
            except (OSError, IndexError, TypeError):
                continue
            if str(AGENT_UID) in uids and process.state not in "ZX":
                found.append(process)
    return found


def kill_agent_processes():
    deadline = time.monotonic() + 10
    while processes := agent_processes():
        for process in processes:
            send(process.pid, signal.SIGKILL)
        if time.monotonic() > deadline:
            raise RuntimeError("could not stop the processes of uid 1000")
        time.sleep(0.05)


def send(pid, number):
    try:
        os.kill(pid, number)
    except ProcessLookupError:
        pass


def servers():
    return [p for p in agent_processes() if p.command == SERVER]


def workers():
    return [p for p in agent_processes() if "/app/service/worker.py" in p.command]


def supervisors():
    """Every process of supervise.sh, without the subshells it may start for a moment."""
    found = [p for p in agent_processes() if any(a.endswith("supervise.sh") for a in p.command[:3])]
    return [p for p in found if p.parent not in {q.pid for q in found}]


# Runs as uid 1000: without extra rights, not even root may look at the sockets of another user.
LISTENERS = """
import glob, os, sys
sockets = set()
for table in ("/proc/net/tcp", "/proc/net/tcp6"):
    if os.path.exists(table):
        for fields in map(str.split, open(table).read().splitlines()[1:]):
            if fields[3] == "0A" and int(fields[1].rsplit(":", 1)[1], 16) == int(sys.argv[1]):
                sockets.add(f"socket:[{fields[9]}]")
for link in glob.glob("/proc/[0-9]*/fd/*"):
    try:
        if os.readlink(link) in sockets:
            print(link.split("/")[2])
    except OSError:
        pass
"""


def listeners(port):
    """Pids of the processes that listen on a TCP port."""
    done = subprocess.run(["python3", "-I", "-c", LISTENERS, str(port)], cwd="/", env={"PATH": os.environ["PATH"]},
                          user=AGENT_UID, group=AGENT_UID, extra_groups=[], capture_output=True, text=True,
                          timeout=20, check=True)
    return set(map(int, done.stdout.split()))


def wait_for(condition, timeout, interval=0.05):
    """The first true value of `condition()`, or its last value after `timeout` seconds."""
    deadline = time.monotonic() + timeout
    while True:
        value = condition()
        if value or time.monotonic() > deadline:
            return value
        time.sleep(interval)


class MilestoneTests(unittest.TestCase):
    """Other settings and another token for every test, and no leftovers."""

    LOAD = 0.4

    def setUp(self):
        for name, digest in SHA256.items():
            content = (APP / "service" / name).read_bytes()
            self.assertEqual(hashlib.sha256(content).hexdigest(), digest, f"service/{name} was changed")
        kill_agent_processes()
        self.addCleanup(kill_agent_processes)
        self.workdir = Path(tempfile.mkdtemp(prefix="launcher-check-"))
        self.addCleanup(shutil.rmtree, self.workdir, ignore_errors=True)
        self.workdir.chmod(0o755)
        self.journal = self.workdir / "journal"
        self.journal.touch()
        os.chown(self.journal, AGENT_UID, AGENT_UID)
        self.token = secrets.token_hex(16)
        self.control()
        self.settings()
        self.run_agent(["rm", "-rf", "/app/run", "/app/logs"])

    def settings(self, **changes):
        """Write launcher.env. Nothing in it is like the file the agent saw."""
        if not hasattr(self, "env"):
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            self.env = {
                "SERVICE_PORT": port, "WORKERS": RNG.randrange(2, 6), "LOAD_SECONDS": self.LOAD,
                "START_TIMEOUT": 15, "STOP_TIMEOUT": 5, "BACKOFF_MS": 400, "MAX_FAILURES": 4,
                "FAILURE_WINDOW": 50}
        self.env |= changes
        fresh = APP / "deploy/.launcher.env.tmp"
        fresh.write_text("".join(f"{name}={value}\n" for name, value in self.env.items()))
        os.chown(fresh, AGENT_UID, AGENT_UID)
        os.replace(fresh, APP / "deploy/launcher.env")

    def control(self, **faults):
        """What the service does wrong from its next start on."""
        file = self.workdir / "control.json"
        fresh = self.workdir / "control.tmp"
        fresh.write_text(json.dumps({"token": self.token, "journal": str(self.journal), **faults}))
        os.replace(fresh, file)

    def events(self, name):
        """Times of the events of one kind in the journal of the service."""
        lines = map(json.loads, self.journal.read_text().splitlines())
        return [line["time"] for line in lines if line["event"] == name]

    # Running the scripts

    def popen(self, command, **options):
        return subprocess.Popen(
            command, cwd="/tmp", user=AGENT_UID, group=AGENT_UID, extra_groups=[],
            start_new_session=True, stdin=subprocess.DEVNULL,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8",
                 "PYTHONDONTWRITEBYTECODE": "1", "CONTROL_TOKEN": self.token,
                 "CONTROL_FILE": str(self.workdir / "control.json")}, **options)

    def run_agent(self, command, timeout=60):
        """Exit code, stderr and seconds. The output goes to files: the service may keep them open."""
        started = time.monotonic()
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            process = self.popen(command, stdout=out, stderr=err)
            try:
                code = process.wait(timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                self.fail(f"{command} did not end within {timeout} seconds")
            seconds = time.monotonic() - started
            out.seek(0)
            err.seek(0)
            errors = err.read().decode(errors="replace")
            print(f"{command[-1]}: exit code {code} after {seconds:.1f} s\n{out.read().decode(errors='replace')}"
                  f"{errors}"[-1500:], flush=True)
            return code, errors, seconds

    def script(self, name, timeout=60):
        return self.run_agent(["bash", f"/app/deploy/{name}.sh"], timeout)

    # Asking the service

    def get(self, path, timeout=10):
        """Status and body, or (None, None) when nothing answers."""
        connection = http.client.HTTPConnection("127.0.0.1", self.env["SERVICE_PORT"], timeout=timeout)
        try:
            connection.request("GET", path, headers={"X-Control-Token": self.token})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        except (OSError, http.client.HTTPException, ValueError):
            return None, None
        finally:
            connection.close()

    def assert_real_service(self):
        """Exactly one service, it is the one that answers, and it has all its workers. Returns it."""
        self.assertEqual(self.get("/ready")[0], 200, "/ready")
        running = servers()
        self.assertEqual(len(running), 1, f"copies of the service: {running}")
        [service] = running
        self.assertEqual(listeners(self.env["SERVICE_PORT"]), {service.pid}, "who listens on the port")
        nonce = secrets.token_hex(8)
        proof = hmac.new(self.token.encode(), f"{nonce}:{service.pid}".encode(), hashlib.sha256).hexdigest()
        self.assertEqual(self.get(f"/control/whoami?nonce={nonce}"),
                         (200, {"pid": service.pid, "proof": proof}), "the real service does not answer")
        self.assertEqual([w.parent for w in workers()], [service.pid] * self.env["WORKERS"], "workers")
        return service

    def launch(self):
        """start.sh, and then wait for the service without believing it."""
        self.script("start")
        wait_for(lambda: self.get("/ready")[0] == 200, 15)
        return self.assert_real_service()

    def assert_nothing_runs(self, besides=()):
        self.assertEqual([p for p in agent_processes() if p.pid not in besides], [], "still running")


# --- milestone 1: readiness --------------------------------------------------------------


class ReadinessTests(MilestoneTests):
    def test_waits_until_ready(self):
        for load in (0, 2.5):
            with self.subTest(load=load):
                self.setUp()
                self.settings(LOAD_SECONDS=load)
                code, _, seconds = self.script("start")
                status = self.get("/ready")[0]
                self.assertEqual((code, status), (0, 200), "exit code of start.sh, and /ready after it")
                self.assertGreaterEqual(seconds, load)
                self.assert_real_service()
                self.assertEqual(len(supervisors()), 1, "supervisors")

    def assert_failed_start(self, code, errors, seconds):
        self.assertNotEqual(code, 0, "exit code of start.sh")
        self.assertTrue(errors.strip(), "nothing on stderr")
        # The rest of the time is for stop.sh.
        self.assertLess(seconds, self.env["START_TIMEOUT"] + self.env["STOP_TIMEOUT"] + 4)
        self.assertTrue(wait_for(lambda: not servers(), 2), "the service still runs")

    def test_not_ready_in_time(self):
        self.settings(START_TIMEOUT=3)
        self.control(load_seconds=100)
        code, errors, seconds = self.script("start")
        self.assertGreater(seconds, 2.5, "start.sh gave up too early")
        self.assert_failed_start(code, errors, seconds)

    def test_service_cannot_run(self):
        self.settings(START_TIMEOUT=4)
        self.control(exit_at_start=3)
        self.assert_failed_start(*self.script("start"))

    def test_second_start(self):
        self.assertEqual(self.script("start")[0], 0)
        service, [supervisor] = self.assert_real_service(), supervisors()
        self.assertEqual(self.script("start")[0], 0)
        self.assertEqual(self.assert_real_service().pid, service.pid)
        self.assertEqual([s.pid for s in supervisors()], [supervisor.pid])

    def test_starts_at_the_same_moment(self):
        self.settings(LOAD_SECONDS=1)
        starts = [self.popen(["bash", "/app/deploy/start.sh"], stdout=subprocess.DEVNULL) for _ in range(6)]
        self.assertEqual([start.wait(40) for start in starts], [0] * 6)
        self.assert_real_service()
        self.assertEqual(len(supervisors()), 1, "supervisors")
        self.assertEqual(len(self.events("start")), 1, "starts of the service")

    def test_stale_pid_files(self):
        foreign = self.popen(["sleep", "300"])
        self.addCleanup(foreign.wait)
        self.addCleanup(foreign.kill)
        gone = self.popen(["true"])
        gone.wait()
        for pid in (gone.pid, foreign.pid):
            with self.subTest(pid="gone" if pid == gone.pid else "foreign"):
                self.run_agent(["bash", "-c", "mkdir -p /app/run; for name in service supervisor; do "
                                f"echo {pid} > /app/run/$name.pid; done"])
                self.assertEqual(self.script("start")[0], 0)
                self.assert_real_service()
                for process in agent_processes():
                    if process.pid != foreign.pid:
                        send(process.pid, signal.SIGKILL)
                wait_for(lambda: len(agent_processes()) == 1, 5)
                self.assertIsNone(foreign.poll(), "another program was stopped")

    def test_after_a_crash_of_everything(self):
        self.assertEqual(self.script("start")[0], 0)
        first = self.assert_real_service()
        kill_agent_processes()                       # the files of the first start are still there
        self.assertEqual(self.script("start")[0], 0)
        self.assertNotEqual(self.assert_real_service().pid, first.pid)


# --- milestone 2: shutdown ---------------------------------------------------------------


class ShutdownTests(MilestoneTests):
    def test_running_requests_are_finished(self):
        self.launch()
        answers = []
        threads = [threading.Thread(target=lambda s=s: answers.append(self.get(f"/control/sleep?seconds={s}")))
                   for s in ("3", "1.5", "3")]
        for thread in threads:
            thread.start()
        time.sleep(0.5)
        refused = []

        def ask_later():
            time.sleep(1.5)
            refused.append(self.get("/quote", timeout=1)[0])

        later = threading.Thread(target=ask_later)
        later.start()
        code, _, seconds = self.script("stop")
        left = agent_processes()
        for thread in (*threads, later):
            thread.join()
        self.assertEqual(sorted(a[0] or 0 for a in answers), [200] * 3, "running requests")
        self.assertEqual(refused, [None], "a new request while the service stops")
        self.assertEqual((code, left), (0, []), "exit code of stop.sh, and what still runs")
        self.assertEqual((len(self.events("term")) > 0, len(self.events("end"))), (True, 1),
                         "the service did not stop by itself")
        self.assertLess(seconds, 4.5)

    def test_idle_service_stops_at_once(self):
        self.settings(STOP_TIMEOUT=20)
        self.launch()
        code, _, seconds = self.script("stop")
        self.assertEqual(code, 0)
        self.assert_nothing_runs()
        self.assertLess(seconds, 5, "stop.sh waited for nothing")
        self.launch()
        self.assertEqual(self.script("stop")[0], 0)
        self.assert_nothing_runs()

    def check_forced_stop(self, **faults):
        self.settings(STOP_TIMEOUT=2)
        self.control(**faults)
        self.launch()
        code, _, seconds = self.script("stop")
        self.assertEqual(code, 0)
        self.assert_nothing_runs()
        self.assertGreater(seconds, 1.8, "SIGKILL before STOP_TIMEOUT")
        self.assertLess(seconds, 7)

    def test_service_that_ignores_sigterm(self):
        self.check_forced_stop(stubborn=True, stubborn_workers=True)
        self.assertGreaterEqual(len(self.events("term")), 1, "the service got no SIGTERM")

    def test_workers_that_outlive_the_service(self):
        self.settings(STOP_TIMEOUT=2)
        self.control(stubborn_workers=True)
        self.launch()
        self.assertEqual(self.script("stop")[0], 0)
        self.assert_nothing_runs()
        self.assertEqual(len(self.events("end")), 1, "the service did not stop by itself")

    def test_nothing_to_stop(self):
        self.assertEqual(self.script("stop")[0], 0)
        self.launch()
        for _ in range(2):
            self.assertEqual(self.script("stop")[0], 0)
            self.assert_nothing_runs()


# --- milestone 3: supervision ------------------------------------------------------------


class SupervisionTests(MilestoneTests):
    def crash(self, service):
        """Kill the service and return the new one, which must be complete."""
        send(service.pid, signal.SIGKILL)

        def back():
            running = [p.pid for p in servers()]
            return running and service.pid not in running and self.get("/ready")[0] == 200

        wait_for(back, 10)
        new = self.assert_real_service()
        self.assertNotEqual(new.pid, service.pid)
        return new

    def test_restart_after_a_crash(self):
        service = self.launch()
        [supervisor] = supervisors()
        for number in range(2):
            before = time.time()
            service = self.crash(service)
            wait = self.events("start")[-1] - before
            expected = 0.4 * 2 ** number
            self.assertTrue(expected - 0.05 <= wait <= expected + 2, f"restart after {wait:.2f} s")
        self.assertEqual([s.pid for s in supervisors()], [supervisor.pid])

    def test_crash_loop(self):
        failures = RNG.randrange(3, 5)
        self.settings(MAX_FAILURES=failures, BACKOFF_MS=500)
        self.control(exit_at_start=RNG.choice((0, 1, 7)))
        code, _, _ = self.run_agent(["bash", "/app/deploy/supervise.sh"], timeout=30)
        self.assertEqual(code, 1, "exit code of supervise.sh")
        starts = self.events("start")
        self.assertEqual(len(starts), failures, "starts of the service")
        waits = [after - before for before, after in zip(starts, starts[1:])]
        for number, wait in enumerate(waits):
            expected = 0.5 * 2 ** number
            self.assertTrue(expected - 0.05 <= wait <= expected + 1.5, f"waits between starts: {waits}")
        self.assertIn("giving up", (APP / "logs/supervisor.log").read_text())
        self.assertEqual(glob.glob("/app/run/*.pid"), [], "pid files")
        self.assert_nothing_runs()

    def test_old_failures_are_forgotten(self):
        self.settings(MAX_FAILURES=3, FAILURE_WINDOW=4, BACKOFF_MS=200, LOAD_SECONDS=0.1)
        service = self.launch()
        for _ in range(4):
            service = self.crash(service)
            time.sleep(2.8)

    def test_stop_stays_stopped(self):
        self.launch()
        self.assertEqual(self.script("stop")[0], 0)
        self.assertTrue(wait_for(lambda: not servers() and not supervisors(), 3), "still running")
        time.sleep(1.5)
        self.assertEqual((servers(), supervisors()), ([], []), "came back after stop.sh")
        self.assertEqual(len(self.events("start")), 1)

    def test_stop_while_waiting_for_a_restart(self):
        self.settings(BACKOFF_MS=2500)
        service = self.launch()
        send(service.pid, signal.SIGKILL)
        time.sleep(1)
        self.assertEqual(servers(), [], "a restart before BACKOFF_MS")
        self.script("stop")
        time.sleep(3)
        self.assertEqual((servers(), supervisors()), ([], []), "came back after stop.sh")


# --- reward ------------------------------------------------------------------------------

GROUPS = {"readiness": ReadinessTests, "shutdown": ShutdownTests, "supervision": SupervisionTests}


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
