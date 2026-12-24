# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for payment-stream, one unittest group per milestone.

The code under /app belongs to the agent, so it never runs inside this process: it runs as
uid 1000 in child processes, and everything owned by that uid is killed between tests and
before the reward is written. Every group writes its own input (log segments, databases) with the
code in this file, so no group depends on another milestone. The data is made up fresh on every
run; CHECK_SEED repeats one.
"""

import gzip
import hashlib
import http.client
import json
import os
import random
import re
import shutil
import signal
import socket
import sqlite3
import struct
import subprocess
import tempfile
import threading
import time
import unittest
import zlib
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

APP = Path("/app")
REWARD_FILE = Path("/logs/verifier/reward.json")
AGENT_UID = 1000
SEED = int(os.environ.get("CHECK_SEED") or int.from_bytes(os.urandom(4), "big"))
RNG = random.Random(SEED)
DECIMALS = {"USD": 2, "EUR": 2, "EGP": 2, "JPY": 0, "KWD": 3}
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


# --- formats of the documents ------------------------------------------------------------


def amount_text(minor, currency):
    """OVERVIEW.md: always as many decimals as the currency has."""
    return f"{Decimal(minor).scaleb(-DECIMALS[currency]):.{DECIMALS[currency]}f}"


def time_text(ms):
    moment = EPOCH + timedelta(milliseconds=ms)
    return f"{moment:%Y-%m-%dT%H:%M:%S}.{ms % 1000:03d}Z"


def encode_record(offset, timestamp, key, value):
    """LOG.md: one record of a segment."""
    key, value = key.encode(), value if isinstance(value, bytes) else value.encode()
    body = struct.pack(">QQH", offset, timestamp, len(key)) + key + value
    return struct.pack(">II", len(body), zlib.crc32(body)) + body


def decode_segment(data):
    """[(offset, timestamp, key, value)]; raises when anything is wrong."""
    records, position = [], 0
    while position < len(data):
        length, crc = struct.unpack_from(">II", data, position)
        body = data[position + 8:position + 8 + length]
        if len(body) != length or zlib.crc32(body) != crc:
            raise AssertionError(f"bad record at byte {position}")
        offset, timestamp, size = struct.unpack_from(">QQH", body)
        records.append((offset, timestamp, body[18:18 + size].decode(), body[18 + size:].decode()))
        position += 8 + length
    return records


# --- processes ---------------------------------------------------------------------------


def process_status(pid):
    """State letter and uids of a process, or (None, []) if it is gone."""
    try:
        status = Path(f"/proc/{pid}/status").read_text()
    except OSError:
        return None, []
    fields = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
    return fields["State"].split()[0], fields["Uid"].split()


def is_alive(pid):
    return process_status(pid)[0] not in (None, "Z")


def agent_pids():
    pids = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            state, uids = process_status(entry.name)
            if state not in (None, "Z") and str(AGENT_UID) in uids:
                pids.append(int(entry.name))
    return pids


def kill_agent_processes():
    deadline = time.monotonic() + 10
    while pids := agent_pids():
        for pid in pids:
            send_signal(pid, signal.SIGKILL)
        if time.monotonic() > deadline:
            raise RuntimeError("could not stop the processes of uid 1000")
        time.sleep(0.05)


def send_signal(pid, number):
    try:
        os.kill(pid, number)
    except ProcessLookupError:
        pass


def wait_for(condition, timeout, interval=0.05):
    """The first true value of `condition()`, or its last value after `timeout` seconds."""
    deadline = time.monotonic() + timeout
    while True:
        value = condition()
        if value or time.monotonic() > deadline:
            return value
        time.sleep(interval)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class MilestoneTests(unittest.TestCase):
    """A scratch directory that uid 1000 can use, and no leftovers from other tests."""

    def setUp(self):
        kill_agent_processes()
        self.workdir = Path(tempfile.mkdtemp(prefix="stream-check-"))
        self.addCleanup(shutil.rmtree, self.workdir, ignore_errors=True)
        self.addCleanup(kill_agent_processes)
        self.data_dir = self.workdir / "data"
        self.data_dir.mkdir()
        self.settings = {"DATA_DIR": str(self.data_dir)}
        self.give_away(self.workdir)

    def give_away(self, *paths):
        """Hand files and folders over to uid 1000."""
        for path in map(str, paths):
            inside = [os.path.join(folder, name) for folder, folders, files in os.walk(path)
                      for name in (*folders, *files)]
            for item in (path, *inside):
                try:
                    os.chown(item, AGENT_UID, AGENT_UID)
                except FileNotFoundError:   # a temporary file of a running consumer
                    pass

    def as_agent(self, **settings):
        return dict(
            cwd=APP, user=AGENT_UID, group=AGENT_UID, extra_groups=[], start_new_session=True,
            env={
                "PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(self.workdir),
                "LANG": "C.UTF-8", "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONWARNINGS": "ignore", "OMP_NUM_THREADS": "1",
                **self.settings, **settings,
            },
        )

    def popen(self, command, **settings):
        """A background process; its output goes to the check log."""
        return subprocess.Popen(command, stdin=subprocess.DEVNULL, **self.as_agent(**settings))

    def run_agent(self, command, timeout=60, **settings):
        """Run to the end. Output goes through files: background children may keep it open."""
        folder = Path(tempfile.mkdtemp(prefix="stream-out-"))
        try:
            with open(folder / "out", "wb") as out, open(folder / "err", "wb") as err:
                process = subprocess.Popen(
                    command, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                    **self.as_agent(**settings))
                try:
                    code = process.wait(timeout)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    raise AssertionError(f"no end after {timeout} s: {command}") from None
            return (code, (folder / "out").read_text(errors="replace"),
                    (folder / "err").read_text(errors="replace"))
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def python(self, module, *args, code=0, timeout=60, **settings):
        """Run a module of the project to the end and return what it printed."""
        actual, stdout, stderr = self.run_agent(
            ["python3", "-m", module, *map(str, args)], timeout, **settings)
        self.assertEqual(actual, code, f"exit code of {module} {args}: {stdout}{stderr}"[-2000:])
        return stdout

    # The log, written and read by hand

    def topic_dir(self, topic):
        return self.data_dir / "log" / topic

    def write_topic(self, topic, partitions, segment_records=None):
        """`partitions` is a list of lists of (timestamp, key, value)."""
        folder = self.topic_dir(topic)
        for number, records in enumerate(partitions):
            (folder / str(number)).mkdir(parents=True, exist_ok=True)
            size = segment_records or max(len(records), 1)
            for first in range(0, len(records), size):
                data = b"".join(encode_record(first + i, *r)
                                for i, r in enumerate(records[first:first + size]))
                self.put_file(folder / str(number) / f"{first:020d}.seg", data)
        self.put_file(folder / "topic.json", json.dumps({"partitions": len(partitions)}).encode())
        self.give_away(self.data_dir)

    def put_file(self, path, data):
        """Write a file in one step: a consumer may be reading it."""
        fresh = self.workdir / "fresh.tmp"
        fresh.write_bytes(data)
        fresh.chmod(0o644)
        os.replace(fresh, path)

    def read_topic(self, topic):
        """All records of every partition, after checking that the files follow LOG.md."""
        folder = self.topic_dir(topic)
        if not (folder / "topic.json").exists():
            return []
        partitions = []
        for number in range(json.loads((folder / "topic.json").read_text())["partitions"]):
            records = []
            for path in sorted((folder / str(number)).glob("*.seg")):
                segment = decode_segment(path.read_bytes())
                if segment:
                    self.assertRegex(path.name, r"^\d{20}\.seg$")
                    self.assertEqual(segment[0][0], int(path.stem), "first offset of a segment")
                records += segment
            offsets = [record[0] for record in records]
            self.assertEqual(offsets, list(range(offsets[0], offsets[0] + len(offsets)))
                             if offsets else [], "offsets have gaps or repeat")
            partitions.append(records)
        return partitions

    def database(self, name, writable=False):
        path = self.data_dir / name
        self.assertTrue(path.exists(), f"{name} does not exist")
        db = sqlite3.connect(f"file:{path}?mode={'rw' if writable else 'ro'}", uri=True, timeout=20)
        self.addCleanup(db.close)
        return db

    def follow(self, module):
        """Start a consumer that keeps running."""
        process = self.popen(["python3", "-m", module])
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def assert_stops(self, process):
        process.terminate()
        try:
            self.assertEqual(process.wait(6), 0, "exit code after SIGTERM")
        except subprocess.TimeoutExpired:
            self.fail("still running 6 seconds after SIGTERM")

    def run_with_kills(self, module, kills):
        """Kill the consumer at random moments, then let it finish."""
        for _ in range(kills):
            process = self.popen(["python3", "-m", module, "--once"])
            try:
                process.wait(RNG.uniform(0.12, 0.6))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            yield
        self.python(module, "--once")

    # HTTP

    def call(self, method, path, body=None, headers=None, timeout=30):
        """Status, JSON body and headers; the status is None when nothing answers."""
        connection = http.client.HTTPConnection(
            "127.0.0.1", int(self.settings["API_PORT"]), timeout=timeout)
        try:
            connection.request(method, path, None if body is None else json.dumps(body),
                               {"Content-Type": "application/json", **(headers or {})})
            response = connection.getresponse()
            status, data, received = response.status, response.read(), response.headers
        except (OSError, http.client.HTTPException):
            return None, None, {}
        finally:
            connection.close()
        try:
            return status, json.loads(data), received
        except ValueError:
            return status, None, received

    def start_api(self, *source_args, source=None, stdout=subprocess.DEVNULL, **settings):
        """The real server; with `source`, a program that starts it."""
        port = str(free_port())
        self.settings["API_PORT"] = port
        command = ["python3", "-c", source, port, *source_args] if source else [
            "python3", "-m", "uvicorn", "ledger.api.main:app", "--host", "127.0.0.1",
            "--port", port, "--no-access-log", "--log-level", "warning"]
        self.api = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=stdout, **self.as_agent(**settings))
        wait_for(lambda: self.api.poll() is not None or self.call("GET", "/healthz")[0] == 200,
                 40, 0.1)
        self.assertEqual(self.call("GET", "/healthz")[0], 200, "the API did not start")

    def stop_api(self):
        os.killpg(self.api.pid, signal.SIGKILL)
        self.api.wait()


# --- milestone 1: log --------------------------------------------------------------------


class LogTests(MilestoneTests):
    LIMIT = 2000

    def setUp(self):
        super().setUp()
        self.settings |= {"SEGMENT_BYTES": str(self.LIMIT), "PARTITIONS": "3"}

    def log(self, *args, code=0):
        return self.python("ledger.log", *args, code=code)

    def append(self, topic, lines, code=0):
        """Append through the command line. A line is a dict, or text for something invalid."""
        file = self.workdir / f"stdin-{RNG.random()}"
        file.write_text("".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in lines))
        file.chmod(0o644)
        actual, stdout, stderr = self.run_agent(
            ["bash", "-c", f"exec python3 -m ledger.log append {topic} < {file}"])
        self.assertEqual(actual, code, f"{stdout}{stderr}"[-1500:])
        return stdout

    def lines(self, count, size=60):
        return [{"key": f"key-{RNG.randrange(40)}-é", "value": RNG.randbytes(RNG.randrange(size)).hex(),
                 "timestamp": RNG.randrange(2**41)} for _ in range(count)]

    def read(self, topic, partition, *args, code=0):
        output = self.log("read", topic, "--partition", partition, *args, code=code)
        return [json.loads(line) for line in output.splitlines()]

    @staticmethod
    def shown(records):
        names = ("offset", "timestamp", "key", "value")
        return [dict(zip(names, record)) for record in records]

    def test_append_and_read(self):
        lines = self.lines(150)
        lines.insert(70, {"key": "big", "value": "x" * 5000, "timestamp": 7})
        self.assertEqual(json.loads(self.append("t", lines[:100])), {"appended": 100})
        self.append("t", lines[100:])
        expected = [[], [], []]
        for line in lines:
            part = expected[zlib.crc32(line["key"].encode()) % 3]
            part.append((len(part), line["timestamp"], line["key"], line["value"]))
        self.assertEqual(self.read_topic("t"), expected)
        for number, records in enumerate(expected):
            # A new segment starts exactly when the next record does not fit any more.
            firsts, size = [], 0
            for record in records:
                length = len(encode_record(*record))
                if not firsts or (size and size + length > self.LIMIT):
                    firsts, size = [*firsts, record[0]], 0
                size += length
            files = sorted((self.topic_dir("t") / str(number)).glob("*.seg"))
            self.assertEqual([int(file.stem) for file in files], firsts, "segments")
            self.assertEqual(self.read("t", number, "--limit", 1000), self.shown(records))
            self.assertEqual(self.read("t", number, "--from", 17, "--limit", 5),
                             self.shown(records[17:22]))
            self.assertEqual(self.read("t", number, "--from", len(records)), [])
        self.append("t", [{"key": "k", "value": "now"}])
        newest = self.read_topic("t")[zlib.crc32(b"k") % 3][-1]
        self.assertAlmostEqual(newest[1] / 1000, time.time(), delta=60)

    def test_concurrent_appends(self):
        writers = [[{"key": f"k{i % 7}", "value": f"{w}:{i}"} for i in range(150)] for w in range(8)]
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda lines: self.append("new", lines), writers))
        partitions = self.read_topic("new")
        self.assertEqual(sorted(r[3] for p in partitions for r in p),
                         sorted(line["value"] for lines in writers for line in lines))
        for number, records in enumerate(partitions):
            for writer, lines in enumerate(writers):
                mine = [r[3] for r in records if r[3].startswith(f"{writer}:")]
                self.assertEqual(mine, [x["value"] for x in lines
                                        if zlib.crc32(x["key"].encode()) % 3 == number], "order")

    def make_log(self, count=30, per_segment=10):
        """One partition, so that every key goes there."""
        records = [(1000 * i, f"k{i}", f"value {i} " + "x" * RNG.randrange(20)) for i in range(count)]
        self.write_topic("t", [records], per_segment)
        folder = self.topic_dir("t") / "0"
        files = [folder / f"{first:020d}.seg" for first in range(0, count, per_segment)]
        return [(i, *record) for i, record in enumerate(records)], files

    def test_interrupted_append(self):
        for number, change in enumerate((
            lambda data, last: data[:last + 3],
            lambda data, last: data[:last + 8],
            lambda data, last: data[:-1],
            lambda data, last: data[:-4] + b"\0\0\0\0",
        )):
            with self.subTest(case=number):
                shutil.rmtree(self.topic_dir("t"), ignore_errors=True)
                records, files = self.make_log()
                last = len(files[-1].read_bytes()) - len(encode_record(*records[-1]))
                files[-1].write_bytes(change(files[-1].read_bytes(), last))
                self.assertEqual(self.read("t", 0), self.shown(records[:29]))
                [info] = json.loads(self.log("info", "t"))
                size = sum(len(encode_record(*record)) for record in records[:29])
                self.assertEqual(info, {"partition": 0, "start": 0, "end": 29, "segments": 3,
                                        "bytes": size})
                self.assertEqual(json.loads(self.log("verify", "t")), {"ok": True, "records": 29})
                self.append("t", [{"key": "a", "value": "new", "timestamp": 5}] * 2)
                self.assertEqual(self.read_topic("t"), [
                    [*records[:29], (29, 5, "a", "new"), (30, 5, "a", "new")]])

    def test_killed_writers(self):
        lines = [{"key": f"k{i % 9}", "value": f"{i}", "timestamp": i} for i in range(4000)]
        done = 0
        for _ in range(4):
            file = self.workdir / "stream"
            file.write_text("".join(json.dumps(line) + "\n" for line in lines[done:]))
            file.chmod(0o644)
            process = self.popen(["bash", "-c", f"exec python3 -m ledger.log append t < {file}"])
            try:
                process.wait(RNG.uniform(0.3, 0.8))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            self.append("t", [{"key": "between", "value": "x"}] * 3)
            values = [r[3] for p in self.read_topic("t") for r in p if r[2] != "between"]
            done = len(values)
            self.assertEqual(sorted(map(int, values)), list(range(done)))

    def test_damage(self):
        records, files = self.make_log()
        size = len(encode_record(*records[20])) + len(encode_record(*records[21]))
        data = bytearray(files[2].read_bytes())
        data[size + 30] ^= 0xFF                      # the third record of the newest segment
        files[2].write_bytes(data)
        self.assertEqual(self.read("t", 0, code=5), self.shown(records[:22]))
        files[1].write_bytes(files[1].read_bytes()[:-2])   # not the newest: no interrupted append
        self.assertEqual(self.read("t", 0, code=5), self.shown(records[:19]))
        self.assertEqual(self.read("t", 0, "--limit", 15), self.shown(records[:15]))
        cut = sum(len(encode_record(*record)) for record in records[10:19])
        result = json.loads(self.log("verify", "t", code=5))
        self.assertEqual(result, {"ok": False, "errors": [
            {"partition": 0, "segment": files[1].name, "position": cut},
            {"partition": 0, "segment": files[2].name, "position": size}]})

    def test_retain(self):
        records, files = self.make_log(50, 10)
        self.assertEqual(json.loads(self.log("retain", "t", "--before", 19000)), {"deleted": 1})
        self.assertEqual(json.loads(self.log("retain", "t", "--before", 29001)), {"deleted": 2})
        self.assertEqual([file.exists() for file in files], [False] * 3 + [True] * 2)
        self.assertEqual(self.read("t", 0, "--from", 4, "--limit", 3), self.shown(records[30:33]))
        self.assertEqual(json.loads(self.log("retain", "t", "--before", 10**12)), {"deleted": 1})
        self.append("t", [{"key": "a", "value": "b", "timestamp": 1}])
        self.assertEqual(self.read_topic("t"), [[*records[40:], (50, 1, "a", "b")]])

        # An old record in a newer segment does not matter: the first one that stays ends it.
        shutil.rmtree(self.topic_dir("t"))
        self.write_topic("t", [[(t, "k", "v") for t in (1, 9, 1, 1, 1, 1)]], 2)
        self.assertEqual(json.loads(self.log("retain", "t", "--before", 5)), {"deleted": 0})

    def test_errors(self):
        self.make_log()
        for command in (["read", "no", "--partition", 0], ["info", "no"], ["verify", "no"],
                        ["retain", "no", "--before", 1], ["read", "t", "--partition", 1]):
            self.log(*command, code=4)
        self.log("compact", "t", code=2)
        good = {"key": "k", "value": "v"}
        for number, bad in enumerate((
                "no json", "[]", {"key": "k"}, {"key": 1, "value": "v"}, {"key": "k", "value": {}},
                {**good, "timestamp": "now"}, {**good, "timestamp": -1}, {**good, "timestamp": 1.5})):
            with self.subTest(line=bad):
                self.append(f"new-{number}", [good, good, bad, good], code=2)
                self.assertEqual(sum(map(len, self.read_topic(f"new-{number}"))), 2)


# --- milestone 2: replica ----------------------------------------------------------------

UNCHANGED = "__unchanged__"
MERCHANTS = ("Nile Books", "Delta Cafe", "O'Hara; --", "سوق القاهرة", "Red Sea Dive")


def random_minor():
    return RNG.choice((RNG.randrange(100), RNG.randrange(10**6), -RNG.randrange(5000),
                       1998, 100000000000001 + RNG.randrange(10**6)))


class Source:
    """A source database that makes random changes and writes them down."""

    def __init__(self):
        self.rows = {"accounts": {}, "payments": {}}
        self.lsn = RNG.randrange(1000)
        self.created = 0
        self.events = []

    def new_row(self, table, id_):
        if table == "accounts":
            return {"id": id_, "name": RNG.choice(("Mona", "Omar", "سارة", "")),
                    "country": RNG.choice(("EG", "KW", "JP")), "status": RNG.choice(("open", "closed"))}
        currency = RNG.choice(list(DECIMALS))
        zone = timezone(timedelta(minutes=RNG.choice((0, 120, 180, -210, 330))))
        moment = EPOCH + timedelta(milliseconds=RNG.randrange(1_770_000_000_000, 1_780_000_000_000))
        return {"id": id_, "account_id": f"a{RNG.randrange(20)}", "merchant": RNG.choice(MERCHANTS),
                "currency": currency, "amount": amount_text(random_minor(), currency),
                "status": RNG.choice(("pending", "settled", "failed")),
                "created_at": moment.astimezone(zone).isoformat(timespec="milliseconds")}

    def change(self):
        table = RNG.choice(("accounts", "payments", "payments"))
        rows = self.rows[table]
        self.lsn += RNG.randrange(1, 5)
        event = {"table": table, "lsn": self.lsn, "before": None, "after": None}
        kind = RNG.random()
        gone = [i for i in range(self.created) if f"{table[0]}{i}" not in rows]
        if len(rows) < 5 or kind < 0.25:
            back = gone and RNG.random() < 0.5         # an id that was deleted comes back
            if back:
                id_ = f"{table[0]}{RNG.choice(gone)}"
            else:
                id_, self.created = f"{table[0]}{self.created}", self.created + 1
            rows[id_] = self.new_row(table, id_)
            event |= {"op": "c", "after": dict(rows[id_])}
            if back and RNG.random() < 0.5:            # with a column that nobody knows any more
                name = "merchant" if table == "payments" else RNG.choice(("name", "country"))
                rows[id_][name] = None
                event |= {"op": "u", "after": {**event["after"], name: UNCHANGED}}
        elif kind < 0.4:
            id_ = RNG.choice(list(rows))
            event |= {"op": "d", "before": RNG.choice(({"id": id_}, rows.pop(id_)))}
            rows.pop(id_, None)
        else:
            old = RNG.choice(list(rows))
            if kind < 0.5:
                new, self.created = f"{table[0]}{self.created}", self.created + 1
                del rows[old]
                rows[new] = self.new_row(table, new)
                event |= {"op": "u", "before": {"id": old}, "after": dict(rows[new])}
            else:
                row = self.new_row(table, old)
                after = dict(row)
                for name in ("name", "country") if table == "accounts" else ("merchant",):
                    if RNG.random() < 0.5:
                        row[name] = rows[old][name]
                        after[name] = UNCHANGED
                rows[old] = row
                event |= {"op": "u", "after": after, "before": RNG.choice((None, {"id": old}, {}))}
        self.events.append(event)


def reference_replica(events):
    """Both tables after applying the events once, in the order of lsn."""
    tables = {"accounts": {}, "payments": {}}
    for event in sorted({e["lsn"]: e for e in events}.values(), key=lambda e: e["lsn"]):
        rows = tables[event["table"]]
        after = event["after"]
        old = (event["before"] or {}).get("id")
        if event["op"] == "d":
            rows.pop(old, None)
            continue
        if event["op"] == "u" and old is not None and old != after["id"]:
            rows.pop(old, None)
        row = rows.setdefault(after["id"], {})
        for name, value in after.items():
            if value != UNCHANGED:
                row[name] = value
    accounts = {(i, r.get("name"), r.get("country"), r["status"]) for i, r in tables["accounts"].items()}
    payments = {
        (i, r["account_id"], r.get("merchant"), r["currency"],
         int(Decimal(r["amount"]).scaleb(DECIMALS[r["currency"]])), r["status"],
         round((datetime.fromisoformat(r["created_at"]) - EPOCH).total_seconds() * 1000))
        for i, r in tables["payments"].items()}
    return accounts, payments


class ReplicaTests(MilestoneTests):
    MODULE = "ledger.replicate"

    def deal(self, events, partitions=3):
        """Put events (dicts or bytes) into random partitions."""
        self.dealt = [[] for _ in range(partitions)]
        for event in events:
            RNG.choice(self.dealt).append(event)
        self.write_topic("changes", [
            [(1, "k", e if isinstance(e, bytes) else json.dumps(e)) for e in part]
            for part in self.dealt], 400)

    def check_replica(self, whole=True):
        """The tables must be what the events before `next_offset` make of them."""
        db = self.database("replica.db")
        db.execute("BEGIN")
        offsets = dict(db.execute("SELECT partition, next_offset FROM offsets WHERE topic = 'changes'"))
        accounts = set(db.execute("SELECT id, name, country, status FROM accounts"))
        payments = set(db.execute("SELECT id, account_id, merchant, currency, amount_minor, status, "
                                  "created_at FROM payments"))
        dead = sorted(db.execute('SELECT topic, partition, "offset", value FROM dead_letters'))
        read = db.execute("SELECT value FROM stats WHERE name = 'events_read'").fetchone()
        db.execute("COMMIT")
        db.close()
        if whole:
            self.assertEqual([offsets.get(p, 0) for p in range(len(self.dealt))],
                             [len(part) for part in self.dealt])
        self.assertEqual((read or [0])[0], sum(offsets.values()), "events_read")
        seen = [part[:offsets.get(p, 0)] for p, part in enumerate(self.dealt)]
        expected = reference_replica([e for part in seen for e in part if isinstance(e, dict)])
        for name, actual, wanted in zip(("accounts", "payments"), (accounts, payments), expected):
            self.assertEqual(actual ^ wanted, set(), f"rows of {name} that differ")
        self.assertEqual([(t, p, o, bytes(v) if not isinstance(v, str) else v.encode())
                          for t, p, o, v in dead],
                         [("changes", p, o, e) for p, part in enumerate(seen)
                          for o, e in enumerate(part) if isinstance(e, bytes)])

    def random_events(self, count):
        source = Source()
        for _ in range(count):
            source.change()
        return source.events

    def test_in_order(self):
        self.deal(self.random_events(400), partitions=1)
        self.python(self.MODULE, "--once")
        self.check_replica()

    def test_any_order_and_repeated(self):
        for _ in range(3):
            shutil.rmtree(self.data_dir)
            self.data_dir.mkdir()
            events = self.random_events(700)
            events += RNG.sample(events, 200)
            RNG.shuffle(events)
            self.deal(events)
            self.python(self.MODULE, "--once")
            self.check_replica()

    def test_more_events_later(self):
        events = self.random_events(600)
        RNG.shuffle(events)
        for end in (200, 201, 600):
            state = RNG.getstate()
            RNG.seed(SEED)                              # the same partitions every time
            self.deal(events[:end])
            RNG.setstate(state)
            self.python(self.MODULE, "--once")
            self.check_replica()

    def test_invalid_events(self):
        source = Source()
        account, payment = source.new_row("accounts", "a1"), source.new_row("payments", "p1")
        payment |= {"currency": "USD", "amount": "1.5"}
        good = {"table": "payments", "op": "c", "lsn": 50, "before": None, "after": payment}

        def changed(**columns):
            return {**good, "after": {**payment, **columns}}

        without = {k: v for k, v in payment.items() if k != "merchant"}
        bad = [b"", b"\xff\xfe", b"{", b"[1]", b"null", {**good, "table": "users"}, {**good, "op": "x"},
               {**good, "table": None}, {**good, "lsn": "7"}, {**good, "lsn": 7.5}, {**good, "lsn": None},
               {**good, "after": None}, {**good, "after": without}, changed(id=""), changed(id=7),
               changed(status=None), changed(account_id=5), changed(amount=1.5), changed(amount="1.505"),
               changed(amount="1e3"), changed(amount=" 1"), changed(amount="1."), changed(amount=""),
               changed(amount="+1"), changed(currency="XXX"), changed(currency="JPY"),
               changed(created_at="yesterday"), changed(created_at="2026-03-01T10:00:00"),
               {**good, "op": "d"}, {**good, "op": "d", "before": {}},
               {"table": "accounts", "op": "c", "lsn": 3, "after": {**account, "name": 3}}]
        bad = [b if isinstance(b, bytes) else json.dumps(b).encode() for b in bad]
        fine = [good, {**good, "lsn": 51, "op": "u", "after": {**payment, "color": "red"}, "ts": 1},
                {"table": "accounts", "op": "c", "lsn": 9, "before": None, "after": account},
                changed(id="p2", currency="KWD", amount="-0.005") | {"lsn": 60},
                changed(id="p3", amount="7") | {"lsn": 61}]
        events = bad + fine
        RNG.shuffle(events)
        self.deal(events)
        self.python(self.MODULE, "--once")
        self.check_replica()
        reasons = self.database("replica.db").execute("SELECT reason FROM dead_letters").fetchall()
        self.assertTrue(all(isinstance(r, str) and r for r, in reasons), "a reason is empty")

    def test_kills(self):
        events = self.random_events(9000)
        RNG.shuffle(events)
        for index in RNG.sample(range(len(events)), 60):
            events[index] = b"broken %d" % index
        self.deal(events)
        for _ in self.run_with_kills(self.MODULE, 7):
            if (self.data_dir / "replica.db").exists():
                try:
                    self.check_replica(whole=False)
                except sqlite3.OperationalError as error:   # killed before the tables were made
                    self.assertIn("no such table", str(error))
        self.check_replica()

    def test_offsets_fit_at_any_moment(self):
        """Every event makes one new row, so for every reader the rows are as many as the offset says."""
        events = []
        for number in range(6000):
            row = {"id": f"a{number}", "name": "Mona", "country": "EG", "status": "open"}
            events.append({"table": "accounts", "op": "c", "lsn": number, "before": None, "after": row})
        self.deal([])
        self.python(self.MODULE, "--once")
        self.deal(events, partitions=1)
        process = self.follow(self.MODULE)
        db = self.database("replica.db")
        seen, deadline = set(), time.monotonic() + 40
        while time.monotonic() < deadline and max(seen, default=0) < 6000 and process.poll() is None:
            offset, read, rows = db.execute(
                "SELECT (SELECT coalesce(sum(next_offset), 0) FROM offsets), (SELECT coalesce(sum(value), 0) "
                "FROM stats WHERE name = 'events_read'), (SELECT count(*) FROM accounts)").fetchone()
            self.assertEqual((read, rows), (offset, offset), "events_read and rows for this offset")
            seen.add(offset)
        self.assertIn(6000, seen)
        self.assertGreater(len(seen), 2, "never seen in the middle")

    def test_two_processes(self):
        events = self.random_events(9000)
        RNG.shuffle(events)
        self.deal([])
        self.python(self.MODULE, "--once")      # the database exists: this is not about creating it
        self.deal(events)
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda _: self.python(self.MODULE, "--once"), range(3)))
        self.check_replica()

    def test_follow(self):
        self.deal([])
        process = self.follow(self.MODULE)
        time.sleep(1.5)
        events = self.random_events(30)
        self.deal(events, partitions=1)

        def arrived():
            try:
                db = self.database("replica.db")
                return db.execute("SELECT sum(next_offset) FROM offsets").fetchone()[0] == 30
            except (sqlite3.Error, AssertionError):
                return False

        self.assertTrue(wait_for(arrived, 3), "not in the replica after 3 seconds")
        self.assert_stops(process)
        self.check_replica()


# --- milestone 3: windows ----------------------------------------------------------------


class WindowTests(MilestoneTests):
    MODULE = "ledger.windows"
    SIZE = 20_000
    LATENESS = 15_000
    START = 1_772_352_000_000

    def setUp(self):
        super().setUp()
        self.settings |= {"WINDOW_SECONDS": "20", "ALLOWED_LATENESS_SECONDS": "15", "PARTITIONS": "2"}

    def random_partitions(self, count, partitions=3):
        """Events in roughly the order of time, with late, repeated and invalid ones."""
        result, number = [], 0
        for partition in range(partitions):
            clock, part = self.START + RNG.randrange(50_000), []
            for _ in range(count):
                clock += RNG.choice((0, 50, 400, 900))
                back = RNG.choice((0, 0, RNG.randrange(20_000), RNG.randrange(70_000)))
                currency = RNG.choice(list(DECIMALS))
                number += 1
                event = {"id": f"e{number}", "merchant": f"m{partition}-{RNG.randrange(3)}",
                         "currency": currency, "amount": amount_text(random_minor(), currency),
                         "time": clock - back}
                kind = RNG.random()
                if kind < 0.1 and part:
                    known = [e for e in part if isinstance(e, dict)]
                    event = RNG.choice(known[-200:]) if known else event
                elif kind < 0.13:
                    event = RNG.choice((
                        b"nothing", {**event, "id": ""}, {**event, "time": str(clock)},
                        {**event, "time": clock + 10**7 + 0.5}, {**event, "amount": 5},
                        {**event, "currency": "XXX", "time": clock + 10**7}, {**event, "merchant": None},
                        {**event, "amount": "0.1234", "time": clock + 10**7}))
                    if isinstance(event, dict):
                        event = json.dumps(event).encode()
                part.append(event)
            result.append(part)
        return result

    def write_events(self, partitions, segment_records=300):
        self.write_topic("payment-events", [
            [(1, "k", e if isinstance(e, bytes) else json.dumps(e)) for e in part]
            for part in partitions], segment_records)

    def reference(self, partitions):
        """WINDOWS.md, one partition after the other."""
        windows, late, rejected = {}, [], []
        clocks = []
        for number, part in enumerate(partitions):
            clock, seen = None, set()
            for offset, event in enumerate(part):
                if isinstance(event, bytes):
                    rejected.append((number, offset))
                    continue
                if event["id"] in seen:
                    continue
                seen.add(event["id"])
                start = event["time"] - event["time"] % self.SIZE
                minor = int(Decimal(event["amount"]).scaleb(DECIMALS[event["currency"]]))
                if clock is not None and start + self.SIZE + self.LATENESS <= clock:
                    late.append((event["id"], event["merchant"], event["currency"], minor, event["time"]))
                else:
                    window = windows.setdefault((event["merchant"], event["currency"], start), [0, 0])
                    window[0] += 1
                    window[1] += minor
                clock = event["time"] if clock is None else max(clock, event["time"])
            clocks.append(clock)
        end = -1 if None in clocks else min(clocks)
        rows = {(*key, *value, int(key[2] + self.SIZE + self.LATENESS <= end))
                for key, value in windows.items()}
        return rows, sorted(late), sorted(rejected)

    def published(self):
        return sorted((r[1], r[2], json.dumps(json.loads(r[3]), sort_keys=True))
                      for part in self.read_topic("window-results") for r in part)

    def check_output(self, partitions):
        rows, late, rejected = self.reference(partitions)
        db = self.database("windows.db")
        actual = set(db.execute(
            "SELECT merchant, currency, start, count, total_minor, final FROM windows"))
        self.assertEqual(actual ^ rows, set(), "windows that differ")
        self.assertEqual(sorted(db.execute(
            "SELECT id, merchant, currency, amount_minor, time FROM late")), late, "late events")
        self.assertEqual(sorted(db.execute('SELECT partition, "offset" FROM rejected')), rejected)
        db.close()
        expected = sorted(
            (start + self.SIZE, merchant, json.dumps({
                "merchant": merchant, "currency": currency, "start": start, "end": start + self.SIZE,
                "count": count, "total": amount_text(total, currency)}, sort_keys=True))
            for merchant, currency, start, count, total, final in rows if final)
        self.assertEqual(self.published(), expected, "records in window-results")
        return expected

    def test_one_run(self):
        partitions = self.random_partitions(1200)
        self.write_events(partitions)
        self.python(self.MODULE, "--once")
        self.assertGreater(len(self.check_output(partitions)), 20)
        self.python(self.MODULE, "--once")
        self.check_output(partitions)

    def test_limits(self):
        def event(number, moment, amount="1.10", merchant="m"):
            return {"id": f"x{number}", "merchant": merchant, "currency": "USD", "amount": amount,
                    "time": self.START + moment}

        first = [event(1, 0), event(2, 19_999), event(3, 20_000), event(4, 34_999),
                 event(5, 5_000),             # the clock is one millisecond before the limit
                 event(6, 35_000), event(7, 19_999, "9.99"),      # and now it is there
                 event(5, 5_000), event(7, 1),                    # known ids
                 event(8, -1, "-0.05"), event(9, 20_000)]
        partitions = [first, []]
        self.write_events(partitions)
        self.python(self.MODULE, "--once")
        self.assertEqual(self.check_output(partitions), [])
        partitions = [first, [event(20, 34_999, merchant="n")]]
        self.write_events(partitions)
        self.python(self.MODULE, "--once")
        self.assertEqual(self.check_output(partitions), [])
        partitions[1].append(event(21, 35_000, merchant="n"))
        self.write_events(partitions)
        self.python(self.MODULE, "--once")
        self.assertEqual(len(self.check_output(partitions)), 1)

    def test_restarts_and_deleted_segments(self):
        partitions = self.random_partitions(900)
        for part in (1, 40, 41, 400, 401, 700, 900):
            current = [p[:part] for p in partitions]
            self.write_events(current, 100)
            for number in range(3):                 # what was read before is not needed any more
                for path in (self.topic_dir("payment-events") / str(number)).glob("*.seg"):
                    if int(path.stem) + 100 <= getattr(self, "read_until", 0):
                        path.unlink()
            self.python(self.MODULE, "--once")
            self.check_output(current)
            self.read_until = part

    def test_results_without_a_saved_database(self):
        partitions = self.random_partitions(600)
        self.write_events([p[:300] for p in partitions])
        self.python(self.MODULE, "--once")
        backup = self.workdir / "backup"
        backup.mkdir()
        for file in self.data_dir.glob("windows.db*"):
            shutil.copy2(file, backup)
        self.write_events(partitions)
        self.python(self.MODULE, "--once")
        self.check_output(partitions)
        # As if the process had died after the appends, before the transaction was over. Twice.
        for _ in range(2):
            for file in self.data_dir.glob("windows.db*"):
                file.unlink()
            for file in backup.iterdir():
                shutil.copy2(file, self.data_dir)
            self.give_away(self.data_dir)
            self.python(self.MODULE, "--once")
            self.check_output(partitions)

    def test_kills_and_two_processes(self):
        partitions = self.random_partitions(3000)
        self.write_events(partitions)
        for _ in self.run_with_kills(self.MODULE, 5):
            pass
        self.check_output(partitions)

        shutil.rmtree(self.data_dir)
        self.data_dir.mkdir()
        partitions = self.random_partitions(1500)
        self.write_events([p[:1] for p in partitions])
        self.python(self.MODULE, "--once")      # the database exists: this is not about creating it
        self.write_events(partitions)
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda _: self.python(self.MODULE, "--once"), range(2)))
        self.check_output(partitions)

    def test_follow(self):
        partitions = self.random_partitions(150)
        self.write_events([p[:100] for p in partitions])
        process = self.follow(self.MODULE)
        time.sleep(2)
        self.write_events(partitions)

        def complete():
            try:
                self.check_output(partitions)
                return True
            except (AssertionError, sqlite3.Error):
                return False

        wait_for(complete, 15, 0.5)
        self.assert_stops(process)
        self.check_output(partitions)


# --- databases for the milestones 4 and 5 ------------------------------------------------

REPLICA_SCHEMA = """
PRAGMA journal_mode = WAL;
CREATE TABLE accounts (id TEXT PRIMARY KEY, name TEXT, country TEXT, status TEXT);
CREATE TABLE payments (id TEXT PRIMARY KEY, account_id TEXT, merchant TEXT, currency TEXT,
                       amount_minor INTEGER, status TEXT, created_at INTEGER);
CREATE TABLE offsets (topic TEXT, partition INTEGER, next_offset INTEGER, PRIMARY KEY (topic, partition));
CREATE TABLE dead_letters (topic TEXT, partition INTEGER, "offset" INTEGER, reason TEXT, value BLOB);
CREATE TABLE stats (name TEXT PRIMARY KEY, value INTEGER);
"""


class ReplicaUser(MilestoneTests):
    """Groups that read a replica written by hand."""

    def make_replica(self):
        db = sqlite3.connect(self.data_dir / "replica.db", timeout=20, isolation_level=None,
                             check_same_thread=False)
        self.addCleanup(db.close)
        db.executescript(REPLICA_SCHEMA)
        db.executemany("INSERT INTO accounts VALUES (?, ?, ?, 'open')",
                       [(f"a{i}", f"Name {i} é", RNG.choice(("EG", "KW"))) for i in range(8)])
        self.give_away(self.data_dir)
        return db

    def make_payment(self, id_, created_at, **columns):
        payment = {"id": id_, "account_id": f"a{RNG.randrange(8)}", "merchant": RNG.choice(MERCHANTS),
                   "currency": RNG.choice(list(DECIMALS)), "amount_minor": random_minor(),
                   "status": RNG.choice(("pending", "settled", "failed")), "created_at": created_at}
        return payment | columns

    @staticmethod
    def insert(db, payments):
        db.execute("BEGIN")
        db.executemany(
            "INSERT OR REPLACE INTO payments VALUES (:id, :account_id, :merchant, :currency, "
            ":amount_minor, :status, :created_at)", payments)
        db.execute("COMMIT")


# --- milestone 4: export -----------------------------------------------------------------


class ExportTests(ReplicaUser):
    ROWS = 7

    def setUp(self):
        super().setUp()
        self.settings["EXPORT_ROWS_PER_FILE"] = str(self.ROWS)
        self.exports = self.data_dir / "exports"

    def export(self, first, last=None, code=0, command="run", **settings):
        output = self.python("ledger.export", command, "--from", first, "--to", last or first,
                             code=code, **settings)
        return json.loads(output) if output.strip() else None

    @staticmethod
    def day_start(day, zone):
        """First millisecond whose local date is `day` or later, by bisection."""
        year, month, number = map(int, day.split("-"))
        middle = int((datetime(year, month, number, tzinfo=UTC) - EPOCH).total_seconds() * 1000)
        low, high = middle - 40 * 3_600_000, middle + 40 * 3_600_000
        while low < high:
            probe = (low + high) // 2
            local = (EPOCH + timedelta(milliseconds=probe)).astimezone(ZoneInfo(zone))
            if f"{local:%Y-%m-%d}" >= day:
                high = probe
            else:
                low = probe + 1
        return low

    @staticmethod
    def next_day(day):
        return str((datetime.fromisoformat(day) + timedelta(days=1)).date())

    def check_day(self, day, payments, zone="Africa/Cairo"):
        """Compare a day with the payments of the replica, and return its manifest."""
        start, end = self.day_start(day, zone), self.day_start(self.next_day(day), zone)
        expected = sorted((p for p in payments if start <= p["created_at"] < end),
                          key=lambda p: (p["created_at"], p["id"].encode()))
        folder = self.exports / f"day={day}"
        manifest = json.loads((folder / "_manifest.json").read_text())
        rows, sizes = [], []
        for file in manifest["files"]:
            content = (folder / file["name"]).read_bytes()
            self.assertTrue(file["name"].endswith(".jsonl.gz"))
            self.assertEqual(hashlib.sha256(content).hexdigest(), file["sha256"])
            lines = [json.loads(line) for line in gzip.decompress(content).decode().splitlines()]
            self.assertEqual(len(lines), file["rows"])
            sizes.append(len(lines))
            rows += lines
        self.assertEqual(rows, [{
            "id": p["id"], "account": self.accounts.get(p["account_id"]), "merchant": p["merchant"],
            "currency": p["currency"], "amount": amount_text(p["amount_minor"], p["currency"]),
            "status": p["status"], "created_at": time_text(p["created_at"])} for p in expected])
        full, rest = divmod(len(rows), self.ROWS)
        self.assertEqual(sizes, [self.ROWS] * full + [rest] * (rest > 0), "rows per file")
        totals = defaultdict(int)
        for p in expected:
            totals[p["currency"]] += p["amount_minor"]
        manifest = {k: v for k, v in manifest.items() if k != "files"}
        self.assertEqual(manifest, {
            "day": day, "timezone": zone, "start": start, "end": end, "rows": len(rows),
            "totals": {c: amount_text(t, c) for c, t in totals.items()}})

    def load_accounts(self, db):
        self.accounts = {i: {"id": i, "name": n, "country": c}
                         for i, n, c in db.execute("SELECT id, name, country FROM accounts")}

    def test_days(self):
        db = self.make_replica()
        self.load_accounts(db)
        payments, number = [], 0
        # The clock changes at midnight in these zones and times, in both directions.
        ranges = [("Africa/Cairo", "2026-04-22", 5), ("Africa/Cairo", "2026-10-28", 4),
                  ("America/Havana", "2026-03-07", 3), ("America/Havana", "2026-10-31", 3),
                  ("Asia/Kolkata", "2026-02-27", 4)]
        for zone, first, count in ranges:
            day = first
            for _ in range(count + 1):
                start = self.day_start(day, zone)
                for moment in (start - 1, start, start + 1, start + 3_600_000 - 1,
                               start + 3_600_000, start - 3_600_000,
                               *(start + RNG.randrange(86_400_000) for _ in range(12))):
                    number += 1
                    payments.append(self.make_payment(f"p{number}", moment))
                day = self.next_day(day)
        payments[3]["account_id"] = "nobody"
        payments += [self.make_payment(f"same-{i}", payments[5]["created_at"]) for i in range(9)]
        self.insert(db, RNG.sample(payments, len(payments)))
        for zone, first, count in ranges:
            with self.subTest(zone=zone, first=first):
                shutil.rmtree(self.exports, ignore_errors=True)
                days = [first]
                while len(days) < count:
                    days.append(self.next_day(days[-1]))
                result = self.export(days[0], days[-1], EXPORT_TIMEZONE=zone)
                self.assertEqual(result, {"written": days, "unchanged": []})
                self.assertEqual(sorted(p.name for p in self.exports.iterdir()),
                                 [f"day={day}" for day in days])
                for day in days:
                    self.check_day(day, payments, zone)

    def files(self, day):
        """Name -> (inode, time of change, content) of everything in the folder of a day."""
        folder = self.exports / f"day={day}"
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in folder.iterdir()}

    def listed(self, day):
        manifest = self.exports / f"day={day}/_manifest.json"
        return {file["name"] for file in json.loads(manifest.read_text())["files"]}

    def test_runs_again(self):
        db = self.make_replica()
        self.load_accounts(db)
        days = ["2026-03-01", "2026-03-02", "2026-03-03"]
        noon = self.day_start(days[0], "Africa/Cairo") + 43_200_000
        payments = [self.make_payment(f"p{i}", noon + RNG.randrange(3_600_000)) for i in range(20)]
        payments += [self.make_payment(f"q{i}", noon + 2 * 86_400_000 + i) for i in range(5)]
        self.insert(db, payments)
        self.assertEqual(self.export(days[0], days[2]), {"written": days, "unchanged": []})
        for day in days:
            self.check_day(day, payments)
        before = [self.files(day) for day in days]
        self.assertEqual(self.export(days[0], days[2]), {"written": [], "unchanged": days})
        self.assertEqual([self.files(day) for day in days], before, "files were touched")

        # The same content gives the same bytes, also much later.
        time.sleep(1.1)
        shutil.rmtree(self.exports)
        self.export(days[0], days[2])
        self.assertEqual([{n: f[2] for n, f in self.files(day).items()} for day in days],
                         [{n: f[2] for n, f in b.items()} for b in before], "other bytes")

        generations = [self.listed(days[0])]
        for change in range(3):
            stray = self.exports / f"day={days[0]}" / f"part-stray-{change}.jsonl.gz"
            stray.write_bytes(b"left by a killed run")
            self.give_away(stray)
            payments[change * 8]["status"] = f"changed-{change}"
            self.insert(db, [payments[change * 8]])
            old = self.files(days[0])
            with open(self.exports / f"day={days[0]}/_manifest.json", "rb") as reader:
                self.assertEqual(self.export(days[0], days[2]),
                                 {"written": days[:1], "unchanged": days[1:]})
                # Whoever has the old manifest open still reads the old one, not a part of the new.
                self.assertEqual(reader.read(), old["_manifest.json"][2], "changed in place")
            self.check_day(days[0], payments)
            generations.append(self.listed(days[0]))
            now = self.files(days[0])
            self.assertEqual(set(now), {"_manifest.json"} | generations[-1] | generations[-2],
                             "files of the current manifest and the one before")
            for name in generations[-2]:
                self.assertEqual(now[name][2], old[name][2], "a file of the manifest before changed")

        name = sorted(self.listed(days[0]))[0]
        (self.exports / f"day={days[0]}" / name).write_bytes(b"damaged")
        self.assertEqual(self.export(days[0])["written"], [days[0]])
        self.check_day(days[0], payments)

    def test_one_moment(self):
        db = self.make_replica()
        noon = self.day_start("2026-03-01", "Africa/Cairo") + 43_200_000
        payments = [self.make_payment(f"p{i}", noon + i, account_id=f"a{i % 8}", currency="USD",
                                      amount_minor=1000, merchant="g0") for i in range(400)]
        self.insert(db, payments)
        db.execute("UPDATE accounts SET name = 'g0'")
        done = threading.Event()

        def write():
            """Every transaction moves money between payments and gives everything a new name."""
            generation = 0
            while not done.is_set():
                generation += 1
                first, second = random.sample(range(400), 2)
                db.execute("BEGIN IMMEDIATE")
                db.execute("UPDATE payments SET merchant = ?", (f"g{generation}",))
                db.execute("UPDATE accounts SET name = ?", (f"g{generation}",))
                db.execute("UPDATE payments SET amount_minor = amount_minor + 7 WHERE id = ?", (f"p{first}",))
                db.execute("UPDATE payments SET amount_minor = amount_minor - 7 WHERE id = ?", (f"p{second}",))
                db.execute("COMMIT")

        writer = threading.Thread(target=write)
        writer.start()
        try:
            for _ in range(8):
                self.export("2026-03-01", EXPORT_ROWS_PER_FILE="150")
                folder = self.exports / "day=2026-03-01"
                manifest = json.loads((folder / "_manifest.json").read_text())
                rows = [json.loads(line) for file in manifest["files"]
                        for line in gzip.decompress((folder / file["name"]).read_bytes()).splitlines()]
                names = {row["merchant"] for row in rows} | {row["account"]["name"] for row in rows}
                self.assertEqual(len(names), 1, f"a mix of states: {names}")
                self.assertEqual(sum(Decimal(row["amount"]) for row in rows), 4000)
                self.assertEqual(manifest["totals"], {"USD": "4000.00"})
        finally:
            done.set()
            writer.join()

    def test_safe_to_read(self):
        db = self.make_replica()
        self.load_accounts(db)
        noon = self.day_start("2026-03-01", "Africa/Cairo") + 43_200_000
        payments = [self.make_payment(f"p{i}", noon + i, merchant="x" * 200) for i in range(3000)]
        self.insert(db, payments)
        self.settings["EXPORT_ROWS_PER_FILE"] = "300"
        folder = self.exports / "day=2026-03-01"
        problems, checked, done = [], [], threading.Event()

        def read():
            while not done.is_set():
                try:
                    manifest = json.loads((folder / "_manifest.json").read_text())
                except FileNotFoundError:
                    if checked:
                        problems.append("the manifest went away")
                    continue
                except ValueError:
                    problems.append("half a manifest")
                    continue
                for file in manifest["files"]:
                    try:
                        content = (folder / file["name"]).read_bytes()
                    except FileNotFoundError:
                        problems.append(f"{file['name']} is missing")
                        continue
                    if hashlib.sha256(content).hexdigest() != file["sha256"]:
                        problems.append(f"{file['name']} has another hash")
                checked.append(1)

        reader = threading.Thread(target=read)
        reader.start()
        try:
            for run in range(10):
                payments[RNG.randrange(3000)]["status"] = f"run-{run}"
                self.insert(db, payments)
                process = self.popen(["python3", "-m", "ledger.export", "run", "--from", "2026-03-01",
                                      "--to", "2026-03-01"])
                try:
                    process.wait(None if run % 3 == 0 else RNG.uniform(0.08, 0.35))
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            self.export("2026-03-01")
        finally:
            done.set()
            reader.join()
        self.assertEqual(sorted(set(problems))[:5], [])
        self.assertTrue(checked)
        self.ROWS = 300
        self.check_day("2026-03-01", payments)

    def test_verify_and_exit_codes(self):
        self.export("2026-03-01", code=4)
        db = self.make_replica()
        days = [f"2026-03-0{n}" for n in range(1, 8)]
        for number, day in enumerate(days[:6]):
            noon = self.day_start(day, "Africa/Cairo") + 43_200_000
            self.insert(db, [self.make_payment(f"p{number}-{i}", noon + i) for i in range(10)])
        self.export(days[0], days[5])
        self.assertEqual(self.export(days[0], days[5], command="verify"),
                         {"ok": days[:6], "damaged": [], "missing": []})

        def manifest(day):
            return self.exports / f"day={day}/_manifest.json"

        def change(day, **fields):
            manifest(day).write_text(json.dumps(json.loads(manifest(day).read_text()) | fields))

        names = [sorted(self.listed(day)) for day in days[:6]]
        (manifest(days[1]).parent / names[1][0]).unlink()
        with open(manifest(days[2]).parent / names[2][1], "ab") as f:
            f.write(b"x")
        change(days[3], rows=11)
        change(days[4], totals={"USD": "0.01"})
        self.assertEqual(self.export(days[0], days[6], command="verify", code=5),
                         {"ok": [days[0], days[5]], "damaged": days[1:5], "missing": [days[6]]})
        self.assertEqual(self.export(days[0], days[5])["written"], days[1:5])
        self.export(days[0], days[5], command="verify")
        self.export(days[1], days[0], code=2)
        self.export("yesterday", days[0], code=2)
        self.export(days[1], days[0], command="verify", code=2)


# --- milestone 5: api --------------------------------------------------------------------


class ApiTests(ReplicaUser):
    START = 1_772_352_000_000

    def get(self, path, code=200, headers=None, **query):
        query = {("from" if k == "from_" else k): v for k, v in query.items() if v is not None}
        status, body, received = self.call("GET", f"{path}?{urlencode(query)}" if query else path,
                                           headers=headers)
        self.assertEqual(status, code, f"GET {path} {query}: {body}")
        self.headers = received
        return body

    @staticmethod
    def shown(p):
        return {"id": p["id"], "account_id": p["account_id"], "merchant": p["merchant"],
                "currency": p["currency"], "amount": amount_text(p["amount_minor"], p["currency"]),
                "status": p["status"], "created_at": time_text(p["created_at"])}

    @staticmethod
    def newest_first(payments):
        return sorted(payments, key=lambda p: (p["created_at"], p["id"]), reverse=True)

    def walk(self, limit, between=None, **query):
        """All pages, one after the other."""
        payments, cursor = [], None
        while True:
            body = self.get("/payments", limit=limit, cursor=cursor, **query)
            payments += body["payments"]
            cursor = body["next_cursor"]
            self.assertLessEqual(len(body["payments"]), limit)
            if payments and not between:
                self.assertTrue(body["payments"], "a cursor to an empty page")
            if cursor is None:
                return payments
            self.assertEqual(len(body["payments"]), limit, "a short page before the last one")
            if between:
                between()

    def many_payments(self, count=230):
        """Many with the same time."""
        return [self.make_payment(f"p{i:04d}", self.START + RNG.randrange(count // 6) * 1000 + 250)
                for i in range(count)]

    def test_pages_and_filters(self):
        db = self.make_replica()
        payments = self.many_payments()
        self.insert(db, payments)
        self.start_api()
        ordered = [self.shown(p) for p in self.newest_first(payments)]
        self.assertEqual(self.walk(50), ordered)
        self.assertEqual(self.walk(1 + RNG.randrange(20)), ordered)
        self.assertEqual(self.walk(46), ordered)                    # the last page is full
        self.assertEqual(len(self.get("/payments")["payments"]), 50)
        self.assertEqual(len(self.get("/payments", limit=200)["payments"]), 200)

        def matching(**filters):
            return [self.shown(p) for p in self.newest_first(payments)
                    if all(p[name] == value for name, value in filters.items())]

        for filters in ({"account_id": "a3"}, {"status": "settled", "currency": "KWD"},
                        {"account_id": "a3", "status": "pending"}, {"account_id": "nobody"}):
            self.assertEqual(self.walk(7, **filters), matching(**filters))
        low, high = self.START + 5_250, self.START + 21_250
        expected = [self.shown(p) for p in self.newest_first(payments) if low <= p["created_at"] < high]
        cairo = (EPOCH + timedelta(milliseconds=low)).astimezone(ZoneInfo("Africa/Cairo"))
        self.assertEqual(self.walk(9, from_=cairo.isoformat(), to=time_text(high)), expected)

        for query in ({"limit": 0}, {"limit": 201}, {"limit": "x"}, {"from_": "2026-03-01T10:00:00"},
                      {"to": "tomorrow"}):
            with self.subTest(query=query):
                self.get("/payments", 422, **query)

    def test_cursors(self):
        db = self.make_replica()
        payments = self.many_payments(100)
        self.insert(db, payments)
        self.start_api()
        cursor = self.get("/payments", limit=10, status="settled")["next_cursor"]
        following = self.get("/payments", limit=5, status="settled", cursor=cursor)["payments"]
        for query in ({}, {"status": "pending"}, {"status": "settled", "currency": "USD"}):
            self.get("/payments", 400, cursor=cursor, **query)
        for position in RNG.sample(range(len(cursor)), 12):
            letter = "A" if cursor[position] != "A" else "B"
            changed = cursor[:position] + letter + cursor[position + 1:]
            self.get("/payments", 400, status="settled", cursor=changed)
        # The last letter can have bits that mean nothing. They count too.
        letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
        for query in ({}, {"status": "failed"}, {"account_id": "a1"}, {"account_id": "a1", "status": "failed"}):
            other = self.get("/payments", limit=1, **query)["next_cursor"]
            if other is None:                       # fewer than two payments fit this filter
                continue
            last = len(other.rstrip("=")) - 1
            if other[last] in letters:
                changed = letters[letters.index(other[last]) ^ 1]
                self.get("/payments", 400, cursor=other[:last] + changed + other[last + 1:], **query)
        for wrong in ("", "x", "MTA=", "é", cursor[:-3], cursor + "AAAA", cursor * 2):
            self.get("/payments", 400, status="settled", cursor=wrong)
        self.stop_api()
        self.start_api()
        self.assertEqual(self.get("/payments", limit=5, status="settled", cursor=cursor)["payments"],
                         following)

    def test_pages_while_payments_change(self):
        db = self.make_replica()
        payments = self.many_payments()
        self.insert(db, payments)
        self.start_api()
        staying = {p["id"] for p in RNG.sample(payments, 150)}
        going = [p["id"] for p in payments if p["id"] not in staying]
        times = [p["created_at"] for p in payments]
        counter = iter(range(10**6))

        def change():
            """New payments everywhere, also with equal times, and others go away."""
            self.insert(db, [self.make_payment(f"p{RNG.randrange(9999):04d}-{next(counter)}",
                                               RNG.choice((RNG.choice(times), max(times) + 1000)))
                             for _ in range(6)])
            for _ in range(min(5, len(going))):
                db.execute("DELETE FROM payments WHERE id = ?", (going.pop(RNG.randrange(len(going))),))

        seen = self.walk(9, change)
        ids = [p["id"] for p in seen]
        self.assertEqual(len(set(ids)), len(ids), "a payment appeared twice")
        self.assertEqual(staying - set(ids), set(), "payments were skipped")
        self.assertEqual(seen, sorted(seen, key=lambda p: (p["created_at"], p["id"]), reverse=True))

    def test_one_payment(self):
        db = self.make_replica()
        payment = self.make_payment("p 1/é", self.START, currency="KWD", amount_minor=-5)
        others = [self.make_payment(f"x{i}", self.START - i, currency=c, amount_minor=m)
                  for i, (c, m) in enumerate((("JPY", 500), ("USD", 7), ("USD", -5), ("KWD", 12345),
                                              ("USD", 90071992547409931)))]
        self.insert(db, [payment | {"id": "p1"}, *others])
        self.start_api()
        for p in others:
            self.assertEqual(self.get(f"/payments/{p['id']}"), self.shown(p))
        body = self.get("/payments/p1")
        self.assertEqual(body, self.shown(payment | {"id": "p1"}))
        self.assertEqual(body["amount"], "-0.005")
        etag = self.headers["ETag"]
        self.assertRegex(etag, r'^"[^"]+"$')
        for header in (etag, f'"other", {etag}', f"W/{etag}", "*"):
            with self.subTest(header=header):
                self.assertIsNone(self.get("/payments/p1", 304, {"If-None-Match": header}))
                self.assertEqual(self.headers["ETag"], etag)
        self.get("/payments/p1", 200, {"If-None-Match": '"other"'})
        db.execute("UPDATE payments SET status = 'refunded' WHERE id = 'p1'")
        self.assertEqual(self.get("/payments/p1", 200, {"If-None-Match": etag})["status"], "refunded")
        self.assertNotEqual(self.headers["ETag"], etag)
        self.get("/payments/nothing", 404)

    def test_balances(self):
        db = self.make_replica()
        payments = [self.make_payment(f"p{i}", self.START + i) for i in range(300)]
        payments = [p for p in payments if p["account_id"] != "a7"]
        payments += [self.make_payment(f"z{i}", self.START, account_id="a0", currency="EUR",
                                       amount_minor=m, status="settled") for i, m in enumerate((10, 20, -30))]
        payments = [p for p in payments if p["id"][0] == "z" or (p["account_id"], p["currency"]) != ("a0", "EUR")]
        self.insert(db, payments)
        self.start_api()
        for number in range(8):
            sums = {"settled": defaultdict(int), "pending": defaultdict(int)}
            for p in payments:
                if p["account_id"] == f"a{number}" and p["status"] in sums:
                    sums[p["status"]][p["currency"]] += p["amount_minor"]
            self.assertEqual(self.get(f"/accounts/a{number}/balance"), {
                "account_id": f"a{number}",
                **{s: {c: amount_text(m, c) for c, m in v.items()} for s, v in sums.items()}})
        self.assertEqual(self.get("/accounts/a0/balance")["settled"]["EUR"], "0.00")
        self.get("/accounts/nobody/balance", 404)

    def test_without_a_replica(self):
        self.start_api()
        paths = ("/payments", "/payments/p1", "/accounts/a1/balance")
        for path in paths:
            self.get(path, 503)
        self.assertFalse((self.data_dir / "replica.db").exists(), "an empty replica was made")
        (self.data_dir / "replica.db").write_bytes(b"this is not a database" * 100)
        for path in paths:
            self.get(path, 503)
        (self.data_dir / "replica.db").unlink()
        db = self.make_replica()
        self.insert(db, [self.make_payment("p1", self.START)])
        for path in paths:
            self.get(path)

    # Events

    def make_events(self, count):
        self.numbers = getattr(self, "numbers", 0) + count
        result = []
        for number in range(self.numbers - count, self.numbers):
            currency = RNG.choice(list(DECIMALS))
            result.append({"id": f"e{number}", "merchant": RNG.choice(MERCHANTS), "currency": currency,
                           "amount": amount_text(random_minor(), currency), "time": RNG.randrange(2**41)})
        return result

    def post(self, events, headers=None):
        return self.call("POST", "/events", {"events": events}, headers)

    def stored(self):
        """(partition, offset) -> event."""
        return {(p, r[0]): (r[2], json.loads(r[3]))
                for p, part in enumerate(self.read_topic("payment-events")) for r in part}

    def test_events(self):
        self.start_api()
        batches = [self.make_events(n) for n in (1, 40, 500)]
        for events in batches:
            status, body, _ = self.post(events)
            self.assertEqual((status, body["accepted"]), (201, len(events)))
            stored = self.stored()
            positions = [(p["partition"], p["offset"]) for p in body["positions"]]
            self.assertEqual([stored[p] for p in positions], [(e["merchant"], e) for e in events])
        self.assertEqual(len(self.stored()), 541)

        [good, second] = self.make_events(2)
        good |= {"currency": "USD", "amount": "1.10"}
        bad = [{**good, "amount": "1.101"}, {**good, "amount": 1.1}, {**good, "amount": "1,1"},
               {**good, "amount": "NaN"}, {**good, "currency": "JPY"}, {**good, "currency": "usd"},
               {**good, "id": ""}, {**good, "id": "x" * 65}, {**good, "merchant": None},
               {**good, "time": -1}, {**good, "time": "5"}, {**good, "time": 1.5}, {**good, "time": True},
               {**good, "extra": 1}, {k: v for k, v in good.items() if k != "id"}, "event", None]
        for event in bad:
            with self.subTest(event=event):
                self.assertEqual(self.post([second, event])[0], 422)
        for body in ({"events": []}, {"events": self.make_events(501)}, {}, [], None, {"events": good},
                     {"events": [good], "more": 1}):
            self.assertEqual(self.call("POST", "/events", body if body is not None else 0)[0], 422)
        self.assertEqual(self.send_raw(b"{not json")[0], 422)
        self.assertEqual(self.send_raw(b"\xff\xfe\x00")[0], 422)
        self.assertEqual(len(self.stored()), 541, "a refused request stored something")

    def send_raw(self, data, chunked=False):
        connection = http.client.HTTPConnection("127.0.0.1", int(self.settings["API_PORT"]), timeout=20)
        try:
            body = (data[i:i + 65536] for i in range(0, len(data), 65536)) if chunked else data
            connection.request("POST", "/events", body, {"Content-Type": "application/json"},
                               encode_chunked=chunked)
            response = connection.getresponse()
            return response.status, response.read()
        except (BrokenPipeError, ConnectionResetError):
            # The server may answer and close before it has read everything.
            return 413, b""
        finally:
            connection.close()

    def test_large_bodies(self):
        self.start_api()
        body = json.dumps({"events": self.make_events(1)}).encode()
        fits = body + b" " * (1024 * 1024 - len(body))
        self.assertEqual(self.send_raw(fits)[0], 201)
        for chunked in (False, True):
            self.assertEqual(self.send_raw(fits + b" ", chunked)[0], 413)
        self.assertEqual(self.send_raw(body, chunked=True)[0], 201)
        self.assertEqual(len(self.stored()), 2)
        self.assertEqual(self.get("/healthz"), {"status": "ok"})

    def test_idempotency(self):
        self.start_api()
        events = self.make_events(5)
        key = {"Idempotency-Key": "k1"}
        self.assertEqual(self.post([{**events[0], "amount": "x"}], key)[0], 422)
        status, first, _ = self.post(events, key)
        self.assertEqual(status, 201)
        self.assertEqual(self.post(events, key)[:2], (200, first))
        self.assertEqual(self.post(events[:4], key)[0], 409)
        self.assertEqual(self.post(self.make_events(5), key)[0], 409)
        self.stop_api()
        self.start_api()
        self.assertEqual(self.post(events, key)[:2], (200, first))
        self.assertEqual(len(self.stored()), 5)

        burst = [self.make_events(3) for _ in range(4)]
        requests = [(b, {"Idempotency-Key": f"burst-{i}"}) for i, b in enumerate(burst)] * 8
        with ThreadPoolExecutor(16) as pool:
            answers = list(pool.map(lambda r: self.post(*r), requests))
        for number in range(4):
            mine = answers[number::4]
            self.assertEqual(sorted(a[0] for a in mine), [200] * 7 + [201])
            self.assertEqual(len({json.dumps(a[1]) for a in mine}), 1)
        self.assertEqual(len(self.stored()), 5 + 12)
        self.assertEqual(self.post(events)[0], 201)          # without a key it is a new request

    def test_rate_limit(self):
        self.start_api(RATE_PER_SECOND="0.4", RATE_BURST="4")
        alice, bob = {"X-Client-Id": "alice"}, {"X-Client-Id": "bob"}
        event = self.make_events(1)
        self.assertEqual([self.post(event, alice)[0] for _ in range(3)], [201] * 3)
        self.assertEqual(self.post([], alice)[0], 422)
        for _ in range(3):
            status, _, headers = self.post(event, alice)
            self.assertEqual(status, 429)
            self.assertIn(headers.get("Retry-After"), ("1", "2", "3"))
        self.assertEqual(self.post(event, bob)[0], 201)
        self.assertEqual(self.post(event)[0], 201)
        self.assertEqual(self.get("/healthz", headers=alice), {"status": "ok"})
        time.sleep(int(self.post(event, alice)[2]["Retry-After"]) + 0.05)
        self.assertEqual([self.post(event, alice)[0] for _ in range(2)], [201, 429])
        self.assertEqual(len(self.stored()), 6)


# --- milestone 6: telemetry --------------------------------------------------------------

# The service with a few routes that do what the test needs.
SERVICE = r"""
import asyncio, logging, sys, time
import uvicorn
from ledger.api.main import app
log = logging.getLogger("ledger")
@app.get("/test/sync/{number}")
def sync_route(number: int, wait: float = 0):
    time.sleep(wait); log.info("inside", extra={"fields": {"number": number}}); return number
@app.get("/test/async/{number}")
async def async_route(number: int, wait: float = 0):
    await asyncio.sleep(wait); log.warning("inside %d", number, extra={"fields": {"number": number}}); return number
@app.get("/test/fail/{text}")
def fail(text: str):
    raise ValueError("two\nlines: " + text)
@app.get("/test/caught")
def caught():
    try:
        raise KeyError("inner")
    except KeyError:
        log.error("caught it", exc_info=True)
@app.get('/test/"odd\\name"')
def odd(): return 1
log.info("starting", extra={"fields": {"card": "4111 1111 1111 1111", "list": ["5500000000000004"]}})
uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), access_log=False, log_level="critical")
"""

SAMPLE = re.compile(r'([a-z_]+)(?:\{((?:[a-z]+="(?:[^"\\\n]|\\\\|\\"|\\n)*",?)*)\})? (\S+)')
LABEL = re.compile(r'([a-z]+)="((?:[^"\\]|\\.)*)"')


def with_luhn(digits):
    """The digits with one more that makes them a valid card number."""
    for last in range(10):
        number = f"{digits}{last}"
        total = sum(sum(divmod(int(d) * (1 + i % 2), 10)) for i, d in enumerate(reversed(number)))
        if total % 10 == 0:
            return number


def reference_alerts(rules, samples, every):
    """TELEMETRY.md: first the condition at every moment, then the states."""
    compare = {">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
               "<": lambda a, b: a < b, "<=": lambda a, b: a <= b}
    moments = list(range(samples[0]["time"], samples[-1]["time"] + 1, every))
    changes = []
    for rule in rules:
        wanted = rule.get("labels", {})
        series = defaultdict(list)
        for s in samples:
            if s["metric"] == rule["metric"] and all(s["labels"].get(k) == v for k, v in wanted.items()):
                series[json.dumps(s["labels"], sort_keys=True)].append((s["time"], s["value"]))
        if rule["kind"] == "absent":
            series = {json.dumps(wanted, sort_keys=True): [p for points in series.values() for p in points]}
        for labels, points in series.items():
            timeline = []
            for t in moments:
                inside = [p for p in points if t - rule["window"] < p[0] <= t]
                value = None
                if rule["kind"] == "absent":
                    timeline.append((t, None, not inside))
                    continue
                if rule["kind"] == "value" and inside:
                    value = inside[-1][1]
                elif rule["kind"] == "rate" and len({p[0] for p in inside}) > 1:
                    grown = sum(b[1] - a[1] if b[1] >= a[1] else b[1] for a, b in zip(inside, inside[1:]))
                    value = grown / (inside[-1][0] - inside[0][0])
                timeline.append((t, value, value is not None
                                 and compare[rule["op"]](value, rule["threshold"])))
            firing, run_start = False, None      # start of the run of conditions that counts now
            for t, value, condition in timeline:
                state = None
                if condition == firing:
                    run_start = None
                else:
                    first = run_start is None
                    run_start = t if first else run_start
                    if t - run_start >= rule.get("keep_firing_for" if firing else "for", 0):
                        state, firing, run_start = "resolved" if firing else "firing", not firing, None
                    elif first and not firing:
                        state = "pending"
                if state:
                    changes.append({"time": t, "alert": rule["name"], "labels": json.loads(labels),
                                    "state": state, "value": value})
    return sorted(changes, key=lambda c: (c["time"], c["alert"], json.dumps(c["labels"], sort_keys=True)))


class TelemetryTests(ReplicaUser):
    def start_service(self):
        self.output = self.workdir / "stdout"
        with open(self.output, "wb") as stdout:
            self.start_api(source=SERVICE, stdout=stdout)

    def entries(self, event="request", **fields):
        """Log lines with these fields. Every line of the output must be a JSON object."""
        result = []
        for line in self.output.read_text().split("\n")[:-1]:
            try:
                entry = json.loads(line)
            except ValueError:
                self.fail(f"not a JSON line: {line[:300]!r}")
            self.assertIsInstance(entry, dict)
            self.assertRegex(entry["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
            result.append(entry)
        return [e for e in result if (event is None or e["event"] == event)
                and all(e.get(k) == v for k, v in fields.items())]

    def request(self, path, method="GET", **headers):
        """Status, body and headers; every response must have ids that fit the log."""
        status, body, received = self.call(
            method, path, headers={k.replace("_", "-"): v for k, v in headers.items()})
        self.assertIsNotNone(status, f"no answer from {path}")
        self.assertTrue(received["X-Request-Id"], "no X-Request-Id")
        self.assertRegex(received["traceparent"] or "", r"^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$")
        return status, body, received

    def logged(self, headers):
        """The request line that belongs to a response."""
        wait_for(lambda: self.entries(request_id=headers["X-Request-Id"]), 3)
        [entry] = self.entries(request_id=headers["X-Request-Id"])
        _, trace_id, span_id, _ = headers["traceparent"].split("-")
        self.assertEqual((entry["trace_id"], entry["span_id"]), (trace_id, span_id))
        return entry

    @staticmethod
    def settle():
        """A request is counted and logged after its response, which may already be here."""
        time.sleep(0.7)

    def metrics(self):
        """(name, labels) -> value, after checking the format."""
        connection = http.client.HTTPConnection("127.0.0.1", int(self.settings["API_PORT"]), timeout=20)
        connection.request("GET", "/metrics")
        response = connection.getresponse()
        text = response.read().decode()
        connection.close()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["Content-Type"].replace(" ", ""),
                         "text/plain;version=0.0.4;charset=utf-8")
        self.assertTrue(text.endswith("\n"))
        types, helps, samples = {}, set(), {}
        for line in text.split("\n")[:-1]:
            if line.startswith("# TYPE "):
                _, _, name, kind = line.split(" ")
                self.assertNotIn(name, types, "a second TYPE line")
                types[name] = kind
            elif line.startswith("# HELP "):
                self.assertNotIn(line.split(" ")[2], helps, "a second HELP line")
                helps.add(line.split(" ")[2])
            else:
                match = SAMPLE.fullmatch(line)
                self.assertTrue(match, f"invalid line: {line!r}")
                name, labels, value = match.groups()
                base = re.sub("_(bucket|sum|count)$", "", name) if "duration" in name else name
                self.assertIn(base, types, f"{name} before its TYPE line")
                self.assertIn(base, helps, f"{name} before its HELP line")
                pairs = tuple(sorted(
                    (k, re.sub(r"\\(.)", lambda m: "\n" if m[1] == "n" else m[1], v))
                    for k, v in LABEL.findall(labels or "")))
                self.assertNotIn((name, pairs), samples, "a sample appears twice")
                samples[name, pairs] = float(value)
        for name, kind in (("http_requests_total", "counter"), ("log_end_offset", "gauge"),
                           ("http_request_duration_seconds", "histogram"), ("replica_lag", "gauge"),
                           ("replica_dead_letters", "gauge")):
            self.assertEqual(types.get(name), kind, name)
        return samples

    @staticmethod
    def key(name, **labels):
        return name, tuple(sorted((k, str(v)) for k, v in labels.items()))

    def test_request_metrics(self):
        self.start_service()
        for number in range(12):
            self.request(f"/test/sync/{number}")
        self.request("/test/async/7?wait=0.3")
        self.request("/test/sync/nothing")
        for path in ("/nowhere", "/nowhere/else", "/wp-admin.php"):
            self.assertEqual(self.request(path)[0], 404)
        self.request("/nowhere", method="BREW")
        self.request("/nowhere", method="STIR")
        self.assertEqual(self.request("/test/fail/x")[0], 500)
        self.request(quote('/test/"odd\\name"'))
        with ThreadPoolExecutor(16) as pool:
            list(pool.map(lambda n: self.request(f"/test/sync/{n}"), range(300)))
        self.settle()
        self.metrics()
        self.settle()
        samples = self.metrics()
        requests = {k[1]: v for k, v in samples.items() if k[0] == "http_requests_total"}
        expected = {
            ("GET", "/test/sync/{number}", 200): 312, ("GET", "/test/sync/{number}", 422): 1,
            ("GET", "/test/async/{number}", 200): 1, ("GET", "unmatched", 404): 3,
            ("GET", "/test/fail/{text}", 500): 1, ("GET", '/test/"odd\\name"', 200): 1,
            ("GET", "/metrics", 200): 1}
        for (method, route, status), count in expected.items():
            key = self.key("", method=method, route=route, status=status)[1]
            self.assertEqual(requests.get(key), count, (method, route, status))
        self.assertEqual(sum(v for k, v in requests.items() if ("method", "other") in k), 2)
        self.assertTrue(requests.get(self.key("", method="GET", route="/healthz", status=200)[1]))
        self.assertLessEqual(len(requests), len(expected) + 2, f"too many series: {list(requests)}")

        bounds = ["0.005", "0.01", "0.025", "0.05", "0.1", "0.25", "0.5", "1", "2.5", "5", "10", "+Inf"]
        for route, count in (("/test/sync/{number}", 313), ("/test/async/{number}", 1)):
            labels = {"method": "GET", "route": route}
            buckets = {dict(k[1])["le"]: v for k, v in samples.items()
                       if k[0] == "http_request_duration_seconds_bucket"
                       and dict(k[1])["route"] == route}
            self.assertEqual(sorted(map(float, buckets)), sorted(map(float, bounds)))
            values = [buckets[b] for b in sorted(buckets, key=float)]
            self.assertEqual(values, sorted(values), "buckets are not cumulative")
            self.assertEqual(values[-1], count)
            self.assertEqual(samples[self.key("http_request_duration_seconds_count", **labels)], count)
            total = samples[self.key("http_request_duration_seconds_sum", **labels)]
            self.assertGreater(total, 0)
        self.assertEqual(values[5], 0, "0.3 seconds are not in the bucket of 0.25")
        self.assertTrue(0.3 <= total < 5, total)

    def test_log_and_replica_metrics(self):
        self.write_topic("payment-events", [[(1, "k", "v")] * n for n in (3, 0)])
        self.start_service()
        samples = self.metrics()
        self.assertEqual(samples[self.key("replica_dead_letters")], 0)
        self.assertEqual([k for k in samples if k[0] == "replica_lag"], [])
        self.write_topic("changes", [[(1, "k", "v")] * n for n in (25, 40, 7, 0)], 10)
        (self.topic_dir("changes") / "1" / f"{0:020d}.seg").unlink()
        samples = self.metrics()

        def lag():
            return [samples[self.key("replica_lag", partition=p)] for p in range(4)]

        self.assertEqual(lag(), [25, 30, 7, 0])
        db = self.make_replica()
        db.executemany("INSERT INTO offsets VALUES (?, ?, ?)",
                       [("changes", 0, 5), ("changes", 1, 4), ("changes", 2, 7), ("other", 0, 25)])
        db.executemany("INSERT INTO dead_letters VALUES ('changes', 0, ?, 'x', 'y')", [(1,), (2,)])
        samples = self.metrics()
        self.assertEqual(lag(), [20, 30, 0, 0])
        self.assertEqual(samples[self.key("replica_dead_letters")], 2)
        ends = {k[1]: v for k, v in samples.items() if k[0] == "log_end_offset"}
        self.assertEqual(ends, {
            self.key("", topic=topic, partition=p)[1]: end
            for topic, all_ends in (("changes", (25, 40, 7, 0)), ("payment-events", (3, 0)))
            for p, end in enumerate(all_ends)})

    def test_request_logs(self):
        self.start_service()
        _, _, headers = self.request("/test/sync/5?wait=0.12&a=1&a=2&empty=&t=" + quote("x\n{\"y\": 1}"),
                                     X_Request_Id="my-id.1_A")
        self.assertEqual(headers["X-Request-Id"], "my-id.1_A")
        entry = self.logged(headers)
        self.assertEqual({k: entry[k] for k in ("level", "method", "route", "path", "query", "status")}, {
            "level": "info", "method": "GET", "route": "/test/sync/{number}", "path": "/test/sync/5",
            "query": {"wait": "0.12", "a": "2", "empty": "", "t": 'x\n{"y": 1}'}, "status": 200})
        self.assertTrue(120 <= entry["duration_ms"] < 3000, entry["duration_ms"])
        self.assertNotIn("error", entry)
        for path, status, level, route in (
                ("/nowhere", 404, "warning", "unmatched"),
                ("/test/sync/x", 422, "warning", "/test/sync/{number}")):
            actual, _, headers = self.request(path)
            entry = self.logged(headers)
            self.assertEqual((actual, entry["status"], entry["level"], entry["route"]),
                             (status, status, level, route))
        status, body, headers = self.request("/test/fail/private")
        self.assertEqual((status, body), (500, {"detail": "internal error",
                                                "request_id": headers["X-Request-Id"]}))
        entry = self.logged(headers)
        self.assertEqual((entry["status"], entry["level"], entry["error"]),
                         (500, "error", "ValueError: two\nlines: private"))
        self.assertIn("Traceback", entry["stack"])
        self.assertIn("in fail", entry["stack"])

        self.settle()
        count = len(self.entries())
        for path in ("/healthz", "/metrics"):
            self.request(path)
        self.request("/test/caught")
        self.settle()
        self.assertEqual(len(self.entries()), count + 1, "/healthz and /metrics are not logged")
        [entry] = self.entries("caught it")
        self.assertEqual((entry["level"], entry["error"]), ("error", "KeyError: 'inner'"))
        self.assertIn("Traceback", entry["stack"])
        self.assertTrue(entry["request_id"])

    def test_ids(self):
        self.start_service()
        trace, parent = "4bf92f3577b34da6a3ce929d0e0e4736", "00f067aa0ba902b7"
        _, _, headers = self.request("/test/sync/1", traceparent=f"00-{trace}-{parent}-00")
        self.assertEqual(self.logged(headers)["trace_id"], trace)
        self.assertNotEqual(headers["traceparent"].split("-")[2], parent)
        self.assertEqual(headers["traceparent"][-3:], "-00")
        for wrong in (f"01-{trace}-{parent}-01", f"00-{trace.upper()}-{parent}-01", f"00-{trace}-{parent}",
                      f"00-{'0' * 32}-{parent}-01", f"00-{trace}-{'0' * 16}-01", "x",
                      f"00-{trace}-{parent}-01-more"):
            with self.subTest(traceparent=wrong):
                _, _, headers = self.request("/nowhere", traceparent=wrong)
                self.assertNotIn(trace, headers["traceparent"].lower())
                self.assertEqual(headers["traceparent"][-3:], "-01")
        for wrong in ("x" * 65, "a b", "a;b", "é"):
            with self.subTest(request_id=wrong):
                _, _, headers = self.request("/nowhere", X_Request_Id=wrong)
                self.assertRegex(headers["X-Request-Id"], r"^[A-Za-z0-9._-]{1,64}$")
        ids = [self.request("/nowhere")[2] for _ in range(20)]
        for position in (0, 1):
            self.assertEqual(len({(h["X-Request-Id"], h["traceparent"])[position] for h in ids}), 20)

    def test_ids_of_simultaneous_requests(self):
        self.start_service()

        def request(number):
            route = "sync" if number % 2 else "async"
            wait = random.uniform(0, 0.08)
            return self.request(f"/test/{route}/{number}?wait={wait}", X_Request_Id=f"r-{number}")[2]

        with ThreadPoolExecutor(20) as pool:
            headers = list(pool.map(request, range(200)))
        wait_for(lambda: len(self.entries()) >= 200, 5, 0.2)
        inside = {e["number"]: e for e in self.entries(None) if e["event"].startswith("inside")}
        self.assertEqual(len(inside), 200)
        requests = {e["request_id"]: e for e in self.entries()}
        for number, received in enumerate(headers):
            entry, request_entry = inside[number], requests[f"r-{number}"]
            _, trace_id, span_id, _ = received["traceparent"].split("-")
            for e in (entry, request_entry):
                self.assertEqual((e["request_id"], e["trace_id"], e["span_id"]),
                                 (f"r-{number}", trace_id, span_id))
            self.assertEqual(entry["level"], "info" if number % 2 else "warning")
            self.assertEqual(entry["event"], "inside" if number % 2 else f"inside {number}")

    def test_nothing_secret(self):
        self.start_service()
        def digits(count):
            return "".join(RNG.choice("123456789") for _ in range(count))

        cards = [with_luhn(digits(count)) for count in (12, 15, 18)]
        card = cards[1]
        spaced = " ".join(card[i:i + 4] for i in range(0, 16, 4))
        dashed = spaced.replace(" ", "-")
        wrong = card[:-1] + str((int(card[-1]) + 1) % 10)
        long = with_luhn(digits(19))
        query = {"Token": "abc", "password": "p", "API_KEY": "k", "secret": "s", "card": "c", "tokens": "seen",
                 "a": f"n {cards[0]}, {cards[2]}!", "b": spaced, "c": dashed, "d": wrong, "e": long,
                 "f": f"card {spaced} ok", "g": f"x{card}y"}
        _, _, headers = self.request(f"/nowhere/{card}?{urlencode(query)}")
        entry = self.logged(headers)
        hidden = "[redacted]"
        self.assertEqual(entry["query"], {
            "Token": hidden, "password": hidden, "API_KEY": hidden, "secret": hidden, "card": hidden,
            "tokens": "seen", "a": f"n {hidden}, {hidden}!", "b": hidden, "c": hidden, "d": wrong,
            "e": long, "f": f"card {hidden} ok", "g": f"x{hidden}y"})
        self.assertEqual(entry["path"], f"/nowhere/{hidden}")
        _, _, headers = self.request(f"/test/fail/{quote(spaced)}")
        entry = self.logged(headers)
        self.assertEqual(entry["error"], f"ValueError: two\nlines: {hidden}")
        self.assertIn(hidden, entry["stack"])
        # Ids stay as they are, even if they look like a card number.
        trace = f"{card}{'a' * 16}"
        _, _, headers = self.request("/nowhere", X_Request_Id=card, traceparent=f"00-{trace}-{'b' * 16}-01")
        self.assertEqual((headers["X-Request-Id"], self.logged(headers)["trace_id"]), (card, trace))
        [entry] = self.entries("starting")
        self.assertEqual((entry["card"], entry["list"]), (hidden, [hidden]))
        self.assertNotIn("request_id", entry)
        output = json.dumps([{k: v for k, v in e.items() if k not in ("request_id", "trace_id")}
                             for e in self.entries(None)])
        for text in (*cards, spaced, dashed):
            self.assertNotIn(text, output)

    # Alerts

    def alerts(self, rules, samples, every=None):
        (self.workdir / "rules.json").write_text(json.dumps(rules))
        (self.workdir / "samples.jsonl").write_text("".join(json.dumps(s) + "\n" for s in samples))
        output = self.python("ledger.alerts", "--rules", self.workdir / "rules.json", "--samples",
                             self.workdir / "samples.jsonl", *(["--every", every] if every else []))
        return [json.loads(line) for line in output.splitlines()]

    def assert_alerts(self, rules, samples, every=15):
        actual, expected = self.alerts(rules, samples, every), reference_alerts(rules, samples, every)
        rounded = [[{**c, "value": None if c["value"] is None else round(c["value"], 6)} for c in changes]
                   for changes in (actual, expected)]
        self.assertEqual(*rounded)
        return expected

    def test_alert_states(self):
        def samples(values, metric="lag", start=1000, step=10, **labels):
            return [{"time": start + step * i, "metric": metric, "labels": labels, "value": v}
                    for i, v in enumerate(values) if v is not None]

        rule = {"name": "A", "metric": "lag", "kind": "value", "window": 10, "op": ">", "threshold": 5}
        states = [(c["time"], c["state"], c["value"]) for c in self.alerts(
            [{**rule, "for": 20, "keep_firing_for": 20}],
            samples([5, 6, 6, 5, 7, 7, 7, 7, 1, 9, 1, 1, None, 8]), 10)]
        self.assertEqual(states, [
            (1010, "pending", 6), (1040, "pending", 7), (1060, "firing", 7), (1120, "resolved", None),
            (1130, "pending", 8)])
        counter = samples([0, 10, 20, 5, 5, 5, 5], "hits")
        rate = {"name": "R", "metric": "hits", "kind": "rate", "window": 30, "op": ">=", "threshold": 0.75}
        self.assertEqual([(c["time"], c["state"], c["value"]) for c in self.alerts([rate], counter, 10)],
                         [(1010, "firing", 1), (1040, "resolved", 0.25)])
        gone = {"name": "N", "metric": "lag", "labels": {"p": "1"}, "kind": "absent", "window": 20}
        data = sorted(samples([1, 1, None, None, 1], p="1") + samples([1] * 6, p="2"), key=lambda s: s["time"])
        self.assertEqual(self.alerts([gone], data, 10), [
            {"time": 1030, "alert": "N", "labels": {"p": "1"}, "state": "firing", "value": None},
            {"time": 1040, "alert": "N", "labels": {"p": "1"}, "state": "resolved", "value": None}])

    def test_random_alerts(self):
        total = 0
        for _ in range(12):
            samples, state = [], {}
            now = RNG.randrange(5000)
            series = [(m, {"p": str(p), "zone": z}) for m in ("lag", "hits") for p in range(2) for z in "ab"]
            for _ in range(70):
                now += RNG.choice((5, 10, 15, 15, 40))
                for number, (metric, labels) in enumerate(series):
                    if RNG.random() < 0.25:
                        continue
                    value = RNG.randrange(20)
                    if metric == "hits":
                        value = state.get(number, 0) + RNG.randrange(12) if RNG.random() < 0.93 else RNG.randrange(3)
                        state[number] = value
                    samples.append({"time": now, "metric": metric, "labels": labels, "value": value})
            rules = [{"name": f"rule-{RNG.randrange(10)}-{i}", "metric": RNG.choice(("lag", "hits")),
                      "kind": kind, "window": RNG.choice((15, 30, 60)),
                      "for": RNG.choice((0, 15, 30, 50)), "keep_firing_for": RNG.choice((0, 0, 20, 45)),
                      **({} if kind == "absent" else {
                          "op": RNG.choice((">", ">=", "<", "<=")),
                          "threshold": RNG.randrange(4, 16) / (1 if kind == "value" else 20)}),
                      **RNG.choice(({}, {"labels": {"p": "1"}}, {"labels": {"zone": "a", "p": "0"}}))}
                     for i, kind in enumerate(("value", "value", "rate", "rate", "absent", "absent"))]
            total += len(self.assert_alerts(rules, samples, RNG.choice((5, 15, 20))))
        self.assertGreater(total, 100)


# --- reward ------------------------------------------------------------------------------

GROUPS = {
    "log": LogTests, "replica": ReplicaTests, "windows": WindowTests,
    "export": ExportTests, "api": ApiTests, "telemetry": TelemetryTests,
}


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
