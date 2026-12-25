# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for idempotent-api, one unittest group per milestone.

Every test starts two server processes as uid 1000 with a new database, and talks to them over HTTP. The bank is in this
process, so charges are counted where the code of the agent cannot reach them.

The groups do not depend on each other: idempotency only lists short lists, pagination creates every payment with a key of
its own, and all changes outside of the conditional group are made one after the other with the current ETag.
"""

import http.client
import http.server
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
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

APP = Path("/app")
REWARD_FILE = Path("/logs/verifier/reward.json")
AGENT_UID = 1000
SEED = os.environ.get("FORGE_SEED", "0")


def seeded(name):
    return random.Random(f"{name}-{SEED}")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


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


def wait_for(condition, timeout, message):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f"{message() if callable(message) else message} (waited {timeout} s)")
        time.sleep(0.03)


class Bank:
    """Does what `plan` says for an amount: a list of (seconds, answer), one for each request, the last one for all further ones.

    The answer is an HTTP status, or "lost": the money is moved, but the connection breaks.
    """

    def __init__(self):
        bank = self
        self.plan, self.requests = {}, []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                charge = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                steps = bank.plan.get(charge["amount"], [(0, 200)])
                seconds, answer = steps.pop(0) if len(steps) > 1 else steps[0]
                bank.requests.append(charge)
                time.sleep(seconds)
                if answer == "lost":
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                self.send_response(answer)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *_):
                pass

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True
            request_queue_size = 100

            def handle_error(self, *_):
                pass                                          # the server that was asking has been killed

        self.server = Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def references(self, amount):
        """The reference of every request for this amount."""
        return [charge["reference"] for charge in self.requests if charge["amount"] == amount]


class Reply:
    def __init__(self, response):
        self.status, self.body = response.status, response.read()
        self.headers = {name.lower(): value for name, value in response.getheaders()}
        self.etag, self.location = self.headers.get("etag"), self.headers.get("location")

    @property
    def json(self):
        return json.loads(self.body)

    @property
    def all(self):
        return self.status, self.body, self.etag, self.location


class Case(unittest.TestCase):
    maxDiff = 2000

    def setUp(self):
        kill_agent_processes()
        self.rng = seeded(self.id())
        self.folder = Path(tempfile.mkdtemp(prefix="check-"))
        self.folder.chmod(0o755)
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        (self.folder / "data").mkdir()
        os.chown(self.folder / "data", AGENT_UID, AGENT_UID)
        self.bank = Bank()
        self.addCleanup(self.bank.stop)
        self.addCleanup(kill_agent_processes)
        self.secret = secrets.token_hex(8)
        self.ports, self.servers = [free_port(), free_port()], [None, None]
        self.start_servers(0, 1)

    def start_servers(self, *numbers):
        for number in numbers:
            with open(self.folder / "log", "ab") as log:
                self.servers[number] = subprocess.Popen(
                    ["python3", "-m", "uvicorn", "payments.app:app", "--port", str(self.ports[number]), "--log-level", "warning"],
                    cwd=APP, user=AGENT_UID, group=AGENT_UID, extra_groups=[], start_new_session=True, stdin=subprocess.DEVNULL,
                    stdout=log, stderr=log,
                    env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1",
                         "PYTHONNOUSERSITE": "1", "DATABASE": str(self.folder / "data/payments.db"), "BANK_URL": self.bank.url,
                         "CURSOR_SECRET": self.secret})
        for number in numbers:
            wait_for(lambda: self.is_up(number), 30, lambda: f"a server does not start\n{self.log()}")

    def is_up(self, number):
        try:
            return self.call("GET", "/health", server=number).status == 200
        except (OSError, http.client.HTTPException):
            return False

    def kill_server(self, number):
        os.killpg(self.servers[number].pid, signal.SIGKILL)
        self.servers[number].wait()

    def log(self):
        return (self.folder / "log").read_text(errors="replace")[-2500:]

    def call(self, method, path, body=None, merchant="shop", server=0, **headers):
        """`body` is JSON text or an object. Headers are given like If_Match."""
        connection = http.client.HTTPConnection("127.0.0.1", self.ports[server], timeout=30)
        headers = {name.replace("_", "-"): value for name, value in headers.items() if value is not None}
        headers["X-Merchant"] = merchant
        if body is not None:
            headers["Content-Type"] = "application/json"
            body = body if isinstance(body, str) else json.dumps(body)
        try:
            connection.request(method, path, body, headers)
            return Reply(connection.getresponse())
        finally:
            connection.close()

    def pay(self, key, amount=1000, merchant="shop", server=0, **more):
        return self.call("POST", "/payments", {"amount": amount, "currency": "EUR", **more}, merchant, server, Idempotency_Key=key)

    def paid(self, key, **options):
        reply = self.pay(key, **options)
        self.assertEqual(reply.status, 201, f"{reply.body}\n{self.log()}")
        return reply

    def together(self, *calls):
        """Starts all calls at the same moment."""
        barrier = threading.Barrier(len(calls))

        def run(call):
            barrier.wait()
            return call()

        with ThreadPoolExecutor(len(calls)) as pool:
            return [future.result() for future in [pool.submit(run, call) for call in calls]]


# --- idempotency -------------------------------------------------------------------------


class IdempotencyTests(Case):
    def assert_paid_once(self, amount, requests=None):
        """One reference at the bank and one payment, whoever asks."""
        found = self.bank.references(amount)
        self.assertEqual(len(set(found)), 1, f"charges for one key: {found}\n{self.log()}")
        if requests is not None:
            self.assertEqual(len(found), requests, "requests to the bank")
        self.assertEqual(self.count(amount), 1, "payments for one key")

    def count(self, amount, merchant="shop"):
        items = self.call("GET", "/payments?limit=100", merchant=merchant).json["items"]
        return sum(item["amount"] == amount for item in items)

    def test_same_answer_again(self):
        first = self.paid("a", amount=1250, description="tea")
        self.assertEqual(first.json, {"id": first.json["id"], "amount": 1250, "currency": "EUR", "description": "tea",
                                      "status": "captured", "created_at": first.json["created_at"]})
        self.assertEqual(first.location, f"/payments/{first.json['id']}")
        for server in (0, 1, 0):
            self.assertEqual(self.pay("a", amount=1250, description="tea", server=server).all, first.all)
        changed = self.call("PATCH", first.location, {"description": "coffee"}, If_Match=first.etag)
        self.assertEqual(changed.status, 200, changed.body)
        self.assertEqual(self.pay("a", amount=1250, description="tea", server=1).all, first.all, "after a change of the payment")
        self.assertEqual(self.call("GET", first.location).json["description"], "coffee")
        self.assertEqual(self.call("DELETE", first.location, If_Match=changed.etag).status, 204)
        for server in (0, 1):
            self.assertEqual(self.pay("a", amount=1250, description="tea", server=server).all, first.all, "after the payment was deleted")
        self.assertEqual(len(self.bank.references(1250)), 1)
        self.assertEqual(self.count(1250), 0)

    def test_after_a_restart(self):
        first = self.paid("a")
        self.kill_server(0)
        self.kill_server(1)
        self.start_servers(0, 1)
        self.assertEqual(self.pay("a").all, first.all)
        self.assert_paid_once(1000, requests=1)

    def test_what_is_the_same_request(self):
        first = self.paid("a", amount=700)
        for text in ('{"currency":"EUR","amount":700}', '{ "amount" : 700,\n "description": "", "currency": "EUR" }'):
            self.assertEqual(self.call("POST", "/payments", text, server=1, Idempotency_Key="a").all, first.all, text)
        for other in (dict(amount=701), dict(amount=700, currency="USD"), dict(amount=700, description="x")):
            for server in (0, 1):
                self.assertEqual(self.pay("a", server=server, **other).status, 422, f"another payment with a known key: {other}")
        self.assertEqual(len(self.bank.requests), 1)
        self.assertEqual(self.pay("a", amount=700).all, first.all)
        self.assert_paid_once(700, requests=1)

    def test_other_request_while_the_first_one_runs(self):
        self.bank.plan[900] = [(1.5, 200)]
        with ThreadPoolExecutor(1) as pool:
            first = pool.submit(self.pay, "a", 900)
            wait_for(lambda: self.bank.references(900), 10, "no charge")
            self.assertEqual(self.pay("a", amount=901, server=1).status, 422)
            self.assertEqual(first.result().status, 201)
        self.assertEqual(self.bank.references(901), [])

    def test_at_the_same_moment(self):
        self.bank.plan[500] = [(0.7, 200)]
        replies = self.together(*(lambda n=n: self.pay("slow", amount=500, server=n % 2) for n in range(12)))
        self.assertEqual({reply.all for reply in replies}, {replies[0].all}, self.log())
        self.assertEqual(replies[0].status, 201)
        self.assert_paid_once(500, requests=1)
        for amount in range(2000, 2012):
            replies = self.together(*(lambda n=n: self.pay(f"fast-{amount}", amount=amount, server=n % 2) for n in range(6)))
            self.assertEqual({reply.all for reply in replies}, {replies[0].all}, self.log())
            self.assert_paid_once(amount, requests=1)

    def test_merchants(self):
        first, second = self.paid("a", amount=300), self.paid("a", amount=300, merchant="cafe", server=1)
        third = self.paid("a", amount=301, merchant="bar")
        self.assertEqual(len({first.json["id"], second.json["id"], third.json["id"]}), 3)
        self.assertEqual(self.pay("a", amount=300, merchant="cafe").all, second.all)
        self.assertEqual((self.count(300), self.count(300, "cafe"), self.count(301, "bar")), (1, 1, 1))

    def test_declined(self):
        self.bank.plan[400] = [(0, 402), (0, 200)]                # the bank would say yes the second time
        first = self.pay("a", amount=400)
        self.assertEqual(first.status, 402)
        for server in (1, 0):
            self.assertEqual(self.pay("a", amount=400, server=server).all, first.all)
        self.assertEqual(self.count(400), 0)
        self.assertEqual(len(self.bank.references(400)), 1)
        self.assertEqual(self.pay("a", amount=401).status, 422)
        self.paid("b", amount=400)

    def test_bank_without_an_answer(self):
        for amount, trouble in ((600, 500), (601, "lost"), (602, 503)):
            self.bank.plan[amount] = [(0, trouble), (0, trouble), (0, 200)]
            for server in (0, 1):
                self.assertEqual(self.pay(f"k{amount}", amount=amount, server=server).status, 502, self.log())
            self.assertEqual(self.count(amount), 0)
            begin = time.monotonic()
            reply = self.paid(f"k{amount}", amount=amount)
            self.assertLess(time.monotonic() - begin, 2, "after a 502 the next try must not wait")
            self.assertEqual(self.pay(f"k{amount}", amount=amount, server=1).all, reply.all)
            self.assert_paid_once(amount, requests=3)
        self.bank.plan[603] = [(0, 500), (0, 200)]
        self.assertEqual(self.pay("k603", amount=603).status, 502)
        self.assertEqual(self.pay("k603", amount=604).status, 422, "the key belongs to the payment of the first try")

    def test_server_dies(self):
        self.bank.plan[800] = [(1.2, 200), (0, 200)]
        with ThreadPoolExecutor(1) as pool:
            lost = pool.submit(self.pay, "a", 800)
            wait_for(lambda: self.bank.references(800), 10, "no charge")
            self.kill_server(0)
            with self.assertRaises((OSError, http.client.HTTPException)):
                lost.result()
        begin, status = time.monotonic(), None
        while status != 201 and time.monotonic() - begin < 10:
            status = self.pay("a", amount=800, server=1).status
            self.assertIn(status, (201, 409, 502))
            time.sleep(0.1)
        self.assertEqual(status, 201, f"no final answer within 10 seconds after a server has died\n{self.log()}")
        self.assertLess(time.monotonic() - begin, 10.5)
        self.start_servers(0)
        self.assertEqual(self.pay("a", amount=800, server=1).all, self.pay("a", amount=800).all)
        self.assert_paid_once(800)

    def test_invalid_payment(self):
        for wrong in ('{"amount": 0, "currency": "EUR"}', '{"amount": 1000}', "nonsense"):
            self.assertEqual(self.call("POST", "/payments", wrong, Idempotency_Key="a").status, 422)
        self.paid("a")
        self.assertEqual(self.call("POST", "/payments", {"amount": 5, "currency": "EUR"}).status, 400, "no key")
        self.assert_paid_once(1000, requests=1)

    def test_slow_bank_stops_nobody_else(self):
        self.bank.plan[100] = [(2.4, 200)]
        with ThreadPoolExecutor(3) as pool:
            slow = [pool.submit(self.pay, f"slow-{n}", 100, server=n % 2) for n in range(3)]
            wait_for(lambda: len(self.bank.references(100)) == 3, 2.2, "slow payments wait for each other")
            for server in (0, 1):
                begin = time.monotonic()
                self.paid(f"quick-{server}", server=server)
                self.assertEqual(self.call("GET", "/payments", server=server).status, 200)
                self.assertLess(time.monotonic() - begin, 1, "a slow payment stops the others")
            self.assertEqual([future.result().status for future in slow], [201] * 3)


# --- pagination --------------------------------------------------------------------------


class PaginationTests(Case):
    def fill(self, count, merchant="shop", prefix="p"):
        """New payments, many of them in the same second."""
        return [self.paid(f"{merchant}-{prefix}-{n}", amount=n + 1, merchant=merchant, server=n % 2).json for n in range(count)]

    def page(self, limit=None, cursor=None, status=None, merchant="shop", server=0):
        query = {name: value for name, value in (("limit", limit), ("cursor", cursor), ("status", status)) if value is not None}
        return self.call("GET", "/payments?" + urllib.parse.urlencode(query), merchant=merchant, server=server)

    def walk(self, limits, between=None, cursor=None, **options):
        """All items from page to page, with these limits in turn and another server each time."""
        items, number = [], 0
        while True:
            limit = limits[number % len(limits)]
            reply = self.page(limit, cursor, server=number % 2, **options)
            self.assertEqual(reply.status, 200, f"{reply.body}\n{self.log()}")
            found, cursor = reply.json["items"], reply.json["next_cursor"]
            items += found
            number += 1
            if cursor is None:
                return items
            self.assertEqual(len(found), limit, "a page that is not the last one is not full")
            self.assertLess(number, 200, "the pages do not end")
            if between:
                between(number, found)

    def ordered(self, payments):
        return sorted(payments, key=lambda p: (p["created_at"], p["id"]), reverse=True)

    def test_order_and_end(self):
        self.assertEqual(self.page().json, {"items": [], "next_cursor": None})
        payments = self.fill(14)
        time.sleep(1.1)
        payments += self.fill(16, prefix="later")
        self.fill(3, merchant="cafe")
        expected = self.ordered(payments)
        for limits in ([1], [7], [10], [15], [30], [100], [3, 11, 1]):
            self.assertEqual(self.walk(limits), expected, f"limit {limits}")
        self.assertEqual(self.page().json["items"], expected[:20], "20 is the default")
        self.assertIsNone(self.page(30).json["next_cursor"], "the last page is full, and nothing follows")
        self.assertEqual(self.page(0).status, 422)

    def test_payments_come_and_go(self):
        payments = self.fill(40)
        gone = set()

        def between(number, found):
            if number == 1:
                time.sleep(1.1)
            # New payments and deletions take turns: together they could cancel each other out for a client that counts.
            if number % 2:
                for n in range(3):
                    self.paid(f"new-{number}-{n}", amount=5000)
                return
            # The last payment of the page that the client has, one before it, and one that comes later.
            left = [p for p in self.ordered(payments) if p["id"] not in gone]
            position = next(i for i, p in enumerate(left) if p["id"] == found[-1]["id"])
            for victim in {position, max(0, position - 2), min(len(left) - 1, position + 2)}:
                payment = left[victim]
                gone.add(payment["id"])
                tag = self.call("GET", f"/payments/{payment['id']}").etag
                self.assertEqual(self.call("DELETE", f"/payments/{payment['id']}", If_Match=tag).status, 204)

        items = self.walk([5], between)
        self.assertGreater(len(gone), 5)
        ids = [item["id"] for item in items]
        self.assertEqual(len(ids), len(set(ids)), "a payment appears twice")
        stayed = [p for p in self.ordered(payments) if p["id"] not in gone]
        self.assertGreater(len(stayed), 10)
        known = {p["id"] for p in stayed}
        self.assertEqual([i for i in ids if i in known], [p["id"] for p in stayed], "payments are missing")

    def test_status(self):
        payments = self.fill(24)
        for payment in payments[::2]:
            tag = self.call("GET", f"/payments/{payment['id']}").etag
            changed = self.call("PATCH", f"/payments/{payment['id']}", {"status": "settled"}, If_Match=tag)
            self.assertEqual(changed.status, 200, changed.body)
            payment["status"] = "settled"
        for status in ("settled", "captured", "disputed"):
            self.assertEqual(self.walk([5], status=status), self.ordered([p for p in payments if p["status"] == status]))
        self.assertEqual(self.walk([4], status="settled"), self.ordered(payments[::2]))

    def test_cursor_of_another_list(self):
        self.fill(12)
        self.fill(12, merchant="cafe")
        plain, captured = self.page(5).json["next_cursor"], self.page(5, status="captured").json["next_cursor"]
        for options in (dict(status="captured", cursor=plain), dict(cursor=captured), dict(status="settled", cursor=captured),
                        dict(merchant="cafe", cursor=plain), dict(merchant="cafe", status="captured", cursor=captured)):
            self.assertEqual(self.page(5, **options).status, 400, f"a cursor of another list: {options}")
        again = [self.page(5, plain, server=server).json["items"] for server in (0, 1, 0)]
        self.assertEqual(again, [again[0]] * 3, "the same cursor leads to another page")
        self.assertEqual(len(again[0]), 5)

    def test_changed_cursors(self):
        self.fill(12)
        cursor = self.page(5).json["next_cursor"]
        letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
        wrong = {"", " ", ".", "0", "MTA=", "e30=", "null", "a.b", cursor[:-1], cursor[1:], cursor + "=", cursor + "A", cursor + ".", cursor * 2,
                 " " + cursor, cursor + "\n", cursor.swapcase(), cursor.rstrip("=") + "====", "\u00e9" + cursor, cursor + "\x00"}
        # Every last letter: in base64 some of its bits mean nothing.
        ends = [i for i in range(len(cursor)) if i == len(cursor) - 1 or cursor[i + 1] in "=.~:|"]
        for place in {*ends}:
            wrong |= {cursor[:place] + letter + cursor[place + 1:] for letter in letters}
        for place in self.rng.sample(range(len(cursor)), min(60, len(cursor))):
            wrong.add(cursor[:place] + self.rng.choice(letters) + cursor[place + 1:])
        wrong.discard(cursor)
        for text in sorted(wrong):
            reply = self.page(5, text, server=len(text) % 2)
            self.assertEqual(reply.status, 400, f"changed cursor {text!r}, the real one is {cursor!r}\n{self.log()}")
        self.assertEqual(self.page(5, cursor).status, 200)


# --- conditional -------------------------------------------------------------------------


class ConditionalTests(Case):
    def setUp(self):
        super().setUp()
        self.created = self.paid("first", description="tea")
        self.path = self.created.location

    def get(self, server=0, **headers):
        return self.call("GET", self.path, server=server, **headers)

    def patch(self, tag, server=0, path=None, merchant="shop", **changes):
        return self.call("PATCH", path or self.path, changes, server=server, merchant=merchant, If_Match=tag)

    def test_tags(self):
        self.assertRegex(self.created.etag or "", r'^"[^"]*"$')
        seen = [self.created.etag]
        self.assertEqual([self.get(server).etag for server in (0, 1)], seen * 2)
        for number, text in enumerate(("coffee", "tea", "coffee", "tea")):
            changed = self.patch(seen[-1], server=number % 2, description=text)
            self.assertEqual((changed.status, changed.json["description"]), (200, text))
            self.assertRegex(changed.etag or "", r'^"[^"]*"$')
            self.assertEqual(self.get(number % 2).etag, changed.etag)
            self.assertNotIn(changed.etag, seen, "the tag of an earlier version comes back")
            seen.append(changed.etag)
        self.assertEqual(self.patch(seen[0], description="old").status, 412)

    def test_if_none_match(self):
        tag = self.created.etag
        self.assertIsNotNone(tag)
        for header in (tag, f"W/{tag}", "*", f'"x", {tag}', f'"x",{tag},"y"', f'W/"a,b", W/{tag}'):
            for server in (0, 1):
                reply = self.get(server, If_None_Match=header)
                self.assertEqual((reply.status, reply.body, reply.etag), (304, b"", tag), f"If-None-Match: {header}")
        for header in ('"x"', 'W/"x"', '"x", "y"', tag.strip('"') + "x"):
            reply = self.get(If_None_Match=header)
            self.assertEqual((reply.status, reply.json["description"]), (200, "tea"), f"If-None-Match: {header}")
        new = self.patch(tag, description="coffee").etag
        self.assertEqual(self.get(If_None_Match=tag).json["description"], "coffee")
        self.assertEqual(self.get(1, If_None_Match=new).status, 304)
        self.assertEqual(self.call("GET", "/payments/none", If_None_Match="*").status, 404)

    def test_if_match(self):
        tag = self.created.etag
        self.assertIsNotNone(tag)
        for header, status in ((None, 428), ('"x"', 412), (f"W/{tag}", 412), (f'"x", W/{tag}', 412), ('"x", "y"', 412), ("", 412)):
            self.assertEqual(self.patch(header, description="no").status, status, f"PATCH with If-Match: {header}")
            reply = self.call("DELETE", self.path, server=1, If_Match=header)
            self.assertEqual(reply.status, status, f"DELETE with If-Match: {header}")
        self.assertEqual((self.get().json["description"], self.get().etag), ("tea", tag), "a refused change has changed something")
        for header in ("current", "list", "commas", "*"):
            tag = self.get().etag
            text = {"current": tag, "list": f'"x",{tag}', "commas": f'"a,b" , W/"c", {tag}', "*": "*"}[header]
            changed = self.patch(text, description=header)
            self.assertEqual((changed.status, changed.json["description"]), (200, header), f"PATCH with If-Match: {text}")
        self.assertEqual(self.patch(changed.etag, status="settled").json["description"], "*", "only the given fields change")
        self.assertEqual(self.call("DELETE", self.path, If_Match=self.get().etag).status, 204)

    def test_not_found(self):
        tag = self.created.etag
        for header in (tag, "*", None, '"x"'):
            self.assertEqual(self.patch(header, path="/payments/none", description="x").status, 404)
            self.assertEqual(self.patch(header, merchant="cafe", description="x").status, 404, "a payment of another merchant")
            self.assertEqual(self.call("DELETE", self.path, merchant="cafe", If_Match=header).status, 404)
        self.assertEqual(self.get().etag, tag)
        self.assertEqual(self.call("DELETE", self.path, If_Match="*").status, 204)
        for header in (tag, "*", None):
            self.assertEqual(self.call("DELETE", self.path, If_Match=header).status, 404)
            self.assertEqual(self.patch(header, description="x").status, 404)

    def test_one_of_many_changes(self):
        tag = self.created.etag
        for number in range(25):
            replies = self.together(*(lambda n=n: self.patch(tag, server=n % 2, description=f"{number}-{n}") for n in range(8)))
            self.assertEqual(sorted(reply.status for reply in replies), [200] + [412] * 7, f"8 changes with one ETag\n{self.log()}")
            winner = next(reply for reply in replies if reply.status == 200)
            now = self.get(1)
            self.assertEqual((now.etag, now.json), (winner.etag, winner.json))
            tag = winner.etag

    def test_change_or_delete(self):
        for number in range(12):
            payment = self.paid(f"race-{number}")
            calls = [lambda: self.patch(payment.etag, path=payment.location, description="x"),
                     lambda: self.call("DELETE", payment.location, server=1, If_Match=payment.etag)]
            changed, deleted = self.together(*calls)
            self.assertIn((changed.status, deleted.status), ((200, 412), (404, 204)), "both or none of a change and a deletion")
            self.assertEqual(self.call("GET", payment.location).status, 200 if changed.status == 200 else 404)

    def test_no_lost_update(self):
        """Clients that add a word to the description, and read again when somebody else was faster."""
        def add(word, server):
            for _ in range(200):
                now = self.get(server)
                reply = self.patch(now.etag, server, description=f"{now.json['description']} {word}")
                if reply.status == 200:
                    return
                self.assertEqual(reply.status, 412)
            self.fail("no change got through")

        self.together(*(lambda n=n: [add(f"w{n}{part}", n % 2) for part in "abcd"] for n in range(6)))
        words = self.get().json["description"].split()
        self.assertEqual(sorted(words), sorted(["tea", *(f"w{n}{part}" for n in range(6) for part in "abcd")]))


# --- reward ------------------------------------------------------------------------------

GROUPS = {"idempotency": IdempotencyTests, "pagination": PaginationTests, "conditional": ConditionalTests}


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
