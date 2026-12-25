# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for edge-gateway, one unittest group per milestone.

The code under /app belongs to the agent, so it never runs inside this process: every check is a
snippet that runs as uid 1000 in a child process, together with real upstream servers (threads of
that child, on 127.0.0.1), a clock the snippet sets, and the gateway. The child hands back plain
JSON. Everything owned by uid 1000 is killed between tests and before the reward is written. The
expected values come from this file: from the reference rate limiter, or from what the upstreams
saw. Each group exercises its own part with routes and responses that the other parts' bugs leave
alone, so the groups do not depend on each other.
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
space = {"args": request["args"]}
exec(request["code"], space)
replies.write(json.dumps(space["result"]))
"""

# Upstream servers, a settable clock and a helper to call the gateway, for every snippet.
PRELUDE = r'''
import json, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from gateway import clock
from gateway.http import Request


class Upstream:
    """An HTTP server that records every request and answers from a plan: target -> list of answers
    {"status", "headers", "body", "delay"}; the last answer of a list repeats."""

    def __init__(self):
        self.calls, self.plans, self.lock = [], {}, threading.Lock()
        upstream = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _any(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                with upstream.lock:
                    upstream.calls.append({"method": self.command, "target": self.path,
                                           "headers": [[k, v] for k, v in self.headers.items()], "body": body.decode()})
                    plan = upstream.plans.get(self.path) or upstream.plans.get("*") or [{}]
                    answer = plan.pop(0) if len(plan) > 1 else plan[0]
                time.sleep(answer.get("delay", 0))
                payload = answer.get("body", "ok " + self.path).encode()
                self.send_response(answer.get("status", 200))
                for name, value in answer.get("headers", []):
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                try:
                    self.wfile.write(payload)
                except OSError:
                    pass

            do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = _any

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def plan(self, target, *answers):
        with self.lock:
            self.plans[target] = [dict(a) for a in answers]

    def count(self, target=None):
        with self.lock:
            return sum(1 for c in self.calls if target is None or c["target"] == target)


NOW = [1000.0]
clock.now = lambda: NOW[0]


def call(gateway, method, url, headers=(), client_ip="10.1.1.1", body=b""):
    path, _, query = url.partition("?")
    answer = gateway.handle(Request(method, path, query, [tuple(h) for h in headers], body, client_ip))
    return {"status": answer.status, "headers": [[k, v] for k, v in answer.headers],
            "body": answer.body.decode("latin-1")}


def header(answer, name):
    for k, v in answer["headers"]:
        if k.lower() == name.lower():
            return v
    return None
'''

# A random 5% of the calls made inside the gateway pause for a moment while other threads run, so a
# read-then-write without a lock loses updates on every Python version and machine.
YIELD = r'''
import os as _os, random as _random, threading as _threading, time as _time
import gateway as _gateway
_LIBRARY = _os.path.dirname(_os.path.abspath(_gateway.__file__))
def _give_way(frame, event, arg):
    if event in ("call", "c_call") and frame.f_code.co_filename.startswith(_LIBRARY) and _random.random() < 0.05:
        _time.sleep(0.00002)
_threading.setprofile(_give_way)
'''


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
    """The snippet's `result`, computed with the gateway under /app in a process of uid 1000."""
    request = json.dumps({"code": (YIELD if threads else "") + PRELUDE + code, "args": args})
    try:
        proc = subprocess.run(
            ["python3", "-c", RUNNER], input=request, capture_output=True, text=True, timeout=timeout,
            cwd=APP, user=AGENT_UID, group=AGENT_UID, extra_groups=[], start_new_session=True,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8",
                 "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(APP)},
        )
    except subprocess.TimeoutExpired:
        raise AssertionError(f"the gateway hung (more than {timeout} s)") from None
    finally:
        kill_agent_processes()
    if proc.returncode != 0:
        raise AssertionError("the child process failed:\n" + proc.stderr[-3000:])
    return json.loads(proc.stdout)


class Checks(unittest.TestCase):
    def setUp(self):
        kill_agent_processes()


def find(headers, name):
    for k, v in headers:
        if k.lower() == name.lower():
            return v
    return None


# --- milestone 1: routing ----------------------------------------------------------------


class RoutingTests(Checks):
    def test_match(self):
        routes = [{"name": "root", "prefix": "/"}, {"name": "api", "prefix": "/api"},
                  {"name": "users", "prefix": "/api/users"}, {"name": "v2", "prefix": "/api/v2"},
                  {"name": "user", "prefix": "/api/user"}]
        RNG.shuffle(routes)
        cases = {"/": "root", "/x": "root", "/api": "api", "/api/": "api", "/apis": "root", "/api/users": "users",
                 "/api/users/7": "users", "/api/usersX": "api", "/api/user": "user", "/api/user/1": "user",
                 "/api/v2/a/b": "v2", "/api/v22": "api", "/static/api": "root"}
        code = "from gateway import proxy\nroutes, paths = args\nresult = [(proxy.match(routes, p) or {}).get('name') for p in paths]"
        # A random order, and the shortest prefixes first: the longest match must win in any order.
        for order in (routes, sorted(routes, key=lambda r: len(r["prefix"]))):
            got = run(code, [order, list(cases)])
            self.assertEqual(dict(zip(cases, got)), cases)
        got = run("from gateway import proxy\nresult = proxy.match(args, '/other')", [{"name": "a", "prefix": "/a"}])
        self.assertIsNone(got, "a path that no prefix matches has no route")

    def test_target(self):
        cases = [({"prefix": "/api", "strip_prefix": True}, "/api/users/1", "a=1&b=2", "/users/1?a=1&b=2"),
                 ({"prefix": "/api", "strip_prefix": True}, "/api", "", "/"),
                 ({"prefix": "/api", "strip_prefix": True}, "/api", "q=1", "/?q=1"),
                 ({"prefix": "/api", "strip_prefix": True}, "/api/", "", "/"),
                 ({"prefix": "/api"}, "/api/x", "y=%20", "/api/x?y=%20"),
                 ({"prefix": "/api", "strip_prefix": False}, "/api", "", "/api"),
                 ({"prefix": "/", "strip_prefix": True}, "/x/y", "", "/x/y"),
                 ({"prefix": "/a/b", "strip_prefix": True}, "/a/b/c", "", "/c")]
        code = "from gateway import proxy\nresult = [proxy.target(r, p, q) for r, p, q, _ in args]"
        self.assertEqual(run(code, cases), [want for *_, want in cases])

    def test_request_headers(self):
        headers = [["Accept", "text/html"], ["Connection", "keep-alive, X-Internal-Token"], ["X-Internal-Token", "s3cret"],
                   ["Host", "shop.example"], ["X-Forwarded-For", "1.2.3.4"], ["Keep-Alive", "timeout=5"],
                   ["te", "trailers"], ["X-Forwarded-For", "5.6.7.8, 9.9.9.9"], ["Proxy-Authorization", "Basic x"],
                   ["Upgrade", "h2c"], ["x-forwarded-host", "old"], ["Cookie", "a=1"], ["Transfer-Encoding", "chunked"],
                   ["Trailer", "Expires"], ["Proxy-Authenticate", "Basic"], ["X-Request-Id", "r1"]]
        code = "from gateway import proxy\nresult = [list(h) for h in proxy.request_headers([tuple(h) for h in args], '10.0.0.9', 'svc:81')]"
        self.assertEqual(run(code, headers), [["Accept", "text/html"], ["Cookie", "a=1"], ["X-Request-Id", "r1"],
                                              ["Host", "svc:81"], ["X-Forwarded-For", "1.2.3.4, 5.6.7.8, 9.9.9.9, 10.0.0.9"],
                                              ["X-Forwarded-Host", "shop.example"]])
        self.assertEqual(run(code, [["A", "1"]]), [["A", "1"], ["Host", "svc:81"], ["X-Forwarded-For", "10.0.0.9"]])
        code = "from gateway import proxy\nresult = [list(h) for h in proxy.response_headers([tuple(h) for h in args])]"
        self.assertEqual(run(code, [["Content-Type", "x"], ["CONNECTION", "close, X-Debug"], ["x-debug", "1"],
                                    ["Keep-Alive", "5"], ["Set-Cookie", "s=1"], ["Transfer-Encoding", "chunked"]]),
                         [["Content-Type", "x"], ["Set-Cookie", "s=1"]])

    def test_forward(self):
        code = """
from gateway import proxy
up = Upstream()
up.plan("/users/5?x=1", {"status": 503, "body": "busy", "headers": [["X-Debug", "1"], ["Connection", "X-Debug"], ["Retry-After", "3"]]})
up.plan("/slow", {"delay": 1.5})
route = {"name": "u", "prefix": "/api", "upstream": up.url, "strip_prefix": True, "timeout": 0.4}
result = {}
answer = proxy.forward(route, Request("GET", "/api/users/5", "x=1", [("Host", "edge"), ("X-Forwarded-For", "7.7.7.7")], b"", "10.2.2.2"))
result["busy"] = [answer.status, answer.body.decode(), [list(h) for h in answer.headers]]
result["seen"] = up.calls[-1]
answer = proxy.forward(route, Request("POST", "/api/items", "", [("Content-Type", "text/plain")], b"hello", "10.2.2.2"))
result["post"] = [answer.status, up.calls[-1]["method"], up.calls[-1]["target"], up.calls[-1]["body"]]
started = time.monotonic()
result["slow"] = [proxy.forward(route, Request("GET", "/api/slow")).status, time.monotonic() - started]
up.server.shutdown(); up.server.server_close()
result["down"] = proxy.forward(route, Request("GET", "/api/x")).status
"""
        got = run(code)
        status, body, headers = got["busy"]
        self.assertEqual((status, body), (503, "busy"), "the upstream's status and body pass through")
        self.assertIsNone(find(headers, "x-debug"), "a header named in the upstream's Connection leaked to the client")
        self.assertEqual(find(headers, "retry-after"), "3")
        seen = got["seen"]
        self.assertEqual(seen["target"], "/users/5?x=1")
        self.assertEqual(find(seen["headers"], "x-forwarded-for"), "7.7.7.7, 10.2.2.2")
        self.assertEqual(find(seen["headers"], "x-forwarded-host"), "edge")
        self.assertEqual(got["post"], [200, "POST", "/items", "hello"])
        self.assertEqual(got["slow"][0], 504, "an upstream that does not answer in time is a 504")
        self.assertLess(got["slow"][1], 1.3, "the route's timeout was not used")
        self.assertEqual(got["down"], 502, "an upstream that cannot be reached is a 502")


# --- milestone 2: caching ----------------------------------------------------------------

CACHE_PRELUDE = """
from gateway.app import Gateway
up = Upstream()
gw = Gateway([{"name": "c", "prefix": "/c", "upstream": up.url}], cache_entries=args.get("entries", 100))
def get(url, headers=()):
    answer = call(gw, "GET", url, headers)
    return [answer["status"], header(answer, "x-cache"), header(answer, "age"), answer["body"]]
"""


class CachingTests(Checks):
    def cache_run(self, code, args=None):
        return run(CACHE_PRELUDE + code, args or {})

    def test_lifetime_and_age(self):
        got = self.cache_run("""
up.plan("/c/a", {"headers": [["Cache-Control", "public, max-age=60"]], "body": "v1"}, {"headers": [["Cache-Control", "max-age=60"]], "body": "v2"})
result = [get("/c/a")]
NOW[0] += 59.75
result.append(get("/c/a"))
NOW[0] += 0.25
result.append(get("/c/a"))
result.append(up.count("/c/a"))
""")
        self.assertEqual(got, [[200, "MISS", None, "v1"], [200, "HIT", "59", "v1"], [200, "MISS", None, "v2"], 2])

    def test_keys(self):
        got = self.cache_run("""
up.plan("*", {"headers": [["Cache-Control", "max-age=100"], ["Vary", "Accept-Language"]]})
r = [get("/c/p?x=1", [["Accept-Language", "de"]]), get("/c/p?x=2", [["Accept-Language", "de"]]),
     get("/c/p?x=1", [["accept-language", "de"]]), get("/c/p?x=1", [["Accept-Language", "fr"]]),
     get("/c/p?x=1"), get("/c/p?x=1"), get("/c/p?x=1", [["Accept-Language", "fr"]])]
up.plan("/c/star", {"headers": [["Cache-Control", "max-age=100"], ["Vary", "*"]]})
r += [get("/c/star"), get("/c/star")]
result = [x[1] for x in r] + [up.count()]
""")
        self.assertEqual(got, ["MISS", "MISS", "HIT", "MISS", "MISS", "HIT", "HIT", "MISS", "MISS", 6])

    def test_what_is_stored(self):
        got = self.cache_run("""
plans = {"/c/nostore": [["Cache-Control", "no-store, max-age=60"]], "/c/private": [["Cache-Control", "private, max-age=60"]],
         "/c/nocache": [["Cache-Control", "max-age=60, no-cache"]], "/c/none": [], "/c/zero": [["Cache-Control", "max-age=0"]],
         "/c/smax": [["Cache-Control", "max-age=1000, s-maxage=10"]], "/c/notfound": [["Cache-Control", "max-age=60"]]}
for target, headers in plans.items():
    up.plan(target, {"headers": headers, "status": 404 if target == "/c/notfound" else 200})
result = {}
for target in plans:
    get(target)
    NOW[0] += 5
    result[target] = get(target)[1]
NOW[0] += 6
result["smax later"] = get("/c/smax")[1]
up.plan("/c/auth", {"headers": [["Cache-Control", "public, max-age=60"]]})
get("/c/auth", [["Authorization", "Bearer a"]])
result["auth"] = [get("/c/auth", [["Authorization", "Bearer a"]])[1], up.count("/c/auth")]
up.plan("/c/fine", {"headers": [["Cache-Control", "max-age=60"], ["Age", "999"], ["X-Cache", "HIT"]]})
first = call(gw, "GET", "/c/fine")
result["own headers"] = [[k, v] for k, v in first["headers"] if k.lower() in ("age", "x-cache")]
""")
        self.assertEqual(got, {"/c/nostore": "MISS", "/c/private": "MISS", "/c/nocache": "MISS", "/c/none": "MISS",
                               "/c/zero": "MISS", "/c/smax": "HIT", "/c/notfound": "MISS", "smax later": "MISS",
                               "auth": [None, 2], "own headers": [["X-Cache", "MISS"]]})

    def test_revalidation(self):
        got = self.cache_run("""
up.plan("/c/e", {"headers": [["Cache-Control", "max-age=10"], ["ETag", '"v1"']], "body": "body-1"},
        {"status": 304, "headers": [["Cache-Control", "max-age=30"], ["ETag", '"v1"']], "body": ""},
        {"status": 304, "headers": [], "body": ""},
        {"headers": [["Cache-Control", "max-age=10"], ["ETag", '"v2"']], "body": "body-2"})
result = [get("/c/e")]
NOW[0] += 10
result.append(get("/c/e"))
result.append(find_inm := [c for c in up.calls if c["target"] == "/c/e"][-1]["headers"])
NOW[0] += 29
result.append(get("/c/e"))
NOW[0] += 1
result.append(get("/c/e"))
result.append(get("/c/e", [["Cache-Control", "no-cache"]]))
result.append(get("/c/e"))
result.append(up.count("/c/e"))
""")
        self.assertEqual(got[0], [200, "MISS", None, "body-1"])
        self.assertEqual(got[1], [200, "REVALIDATED", "0", "body-1"], "a 304 answers with the stored response")
        self.assertEqual(find(got[2], "if-none-match"), '"v1"', "the revalidation must send If-None-Match")
        self.assertEqual(got[3], [200, "HIT", "29", "body-1"], "a 304 with max-age=30 renews the entry for 30 s")
        self.assertEqual(got[4], [200, "REVALIDATED", "0", "body-1"], "a 304 without a lifetime keeps the old one")
        self.assertEqual(got[5], [200, "MISS", None, "body-2"], "Cache-Control: no-cache from the client revalidates")
        self.assertEqual(got[6], [200, "HIT", "0", "body-2"], "a 200 replaces the entry")
        self.assertEqual(got[7], 4)

    def test_least_recently_used(self):
        got = self.cache_run("""
up.plan("*", {"headers": [["Cache-Control", "max-age=1000"]]})
for url in ("/c/a", "/c/b", "/c/a", "/c/c", "/c/a", "/c/b", "/c/c"):
    get(url)
    NOW[0] += 1
result = up.count()
""", {"entries": 2})
        # a, b stored; a used; c evicts b (least recently used); a hit; b evicts c; c evicts a
        self.assertEqual(got, 5)


# --- milestone 3: coalescing -------------------------------------------------------------


class CoalescingTests(Checks):
    def test_single_flight(self):
        got = run("""
from gateway.flight import SingleFlight
flight = SingleFlight()
route = {"name": "r"}
calls, lock = [], threading.Lock()
def slow(tag, seconds=0.3):
    def fn():
        with lock:
            calls.append(tag)
        time.sleep(seconds)
        return "result-" + tag
    return fn
def burst(requests, fns):
    out = [None] * len(requests)
    def one(i):
        try:
            out[i] = flight.run(route, requests[i], fns[i])
        except Exception as exc:
            out[i] = "raised " + type(exc).__name__ + ":" + str(exc)
    threads = [threading.Thread(target=one, args=(i,)) for i in range(len(requests))]
    for t in threads: t.start(); time.sleep(0.005)
    for t in threads: t.join(10)
    return out
same = [Request("GET", "/x", "a=1", [("Accept", "json"), ("X-A", "1")]) for _ in range(6)]
same[3] = Request("GET", "/x", "a=1", [("x-a", "1"), ("ACCEPT", "json")])
result = {"same": [burst(same, [slow(str(i)) for i in range(6)]), list(calls)]}
calls.clear()
result["again"] = [flight.run(route, same[0], slow("again", 0)), list(calls)]
calls.clear()
other = [Request("GET", "/x", "a=2"), Request("GET", "/y"), Request("HEAD", "/x", "a=1"), Request("GET", "/x", "a=1", [("Accept", "xml")]),
         Request("POST", "/x"), Request("POST", "/x")]
started = time.monotonic()
result["different"] = [len(set(burst(other, [slow(str(i)) for i in range(6)]))), sorted(calls), time.monotonic() - started]
def boom():
    time.sleep(0.3)
    raise ValueError("upstream exploded")
calls.clear()
result["error"] = burst([Request("GET", "/e")] * 4, [boom] + [slow("never")] * 3)
result["after error"] = [flight.run(route, Request("GET", "/e"), slow("fresh", 0))]
other_route = {"name": "s"}
calls.clear()
out = [None, None]
t = threading.Thread(target=lambda: out.__setitem__(0, flight.run(route, Request("GET", "/z"), slow("r"))))
t.start(); time.sleep(0.05)
out[1] = flight.run(other_route, Request("GET", "/z"), slow("s"))
t.join()
result["routes"] = sorted(calls)
""", timeout=60)
        results, calls = got["same"]
        self.assertEqual(len(calls), 1, f"6 identical requests in flight called the upstream {len(calls)} times")
        self.assertEqual(results, ["result-" + calls[0]] * 6, "every identical request gets the shared result")
        self.assertEqual(got["again"], ["result-again", ["again"]], "a finished call must not be remembered")
        distinct, calls, seconds = got["different"]
        self.assertEqual(calls, ["0", "1", "2", "3", "4", "5"], "requests that are not identical (or not GET/HEAD) must not share")
        self.assertLess(seconds, 1.2, "requests that are not identical waited for each other")
        self.assertEqual(got["error"], ["raised ValueError:upstream exploded"] * 4, "an error reaches every waiting request")
        self.assertEqual(got["after error"], ["result-fresh"], "after an error the next request calls again")
        self.assertEqual(got["routes"], ["r", "s"], "requests for different routes must not share")

    def test_through_the_gateway(self):
        got = run("""
from gateway.app import Gateway
up = Upstream()
gw = Gateway([{"name": "c", "prefix": "/c", "upstream": up.url}])
up.plan("/c/hot", {"delay": 0.4, "headers": [["Cache-Control", "no-store"]], "body": "hot"})
up.plan("/c/fail", {"delay": 0.4, "status": 503, "body": "down"}, {"status": 200, "body": "up again"})
def burst(url, n):
    out = [None] * n
    threads = [threading.Thread(target=lambda i=i: out.__setitem__(i, call(gw, "GET", url)["body"])) for i in range(n)]
    for t in threads: t.start(); time.sleep(0.01)
    for t in threads: t.join(10)
    return out
result = {"hot": [burst("/c/hot", 8), up.count("/c/hot")], "fail": [burst("/c/fail", 5), up.count("/c/fail")]}
result["next"] = [call(gw, "GET", "/c/fail")["body"], up.count("/c/fail")]
""", timeout=60)
        self.assertEqual(got["hot"], [["hot"] * 8, 1], "8 identical requests at once must make 1 upstream call")
        self.assertEqual(got["fail"], [["down"] * 5, 1], "a failed shared call answers every waiting request")
        self.assertEqual(got["next"], ["up again", 2], "after the shared call the next request goes upstream again")


# --- milestone 4: ratelimit --------------------------------------------------------------


def ref_bucket_run(capacity, rate, events):
    """Reference answers for [(time, client)] on one route: [allowed, remaining or retry-after]."""
    buckets, out = {}, []
    for now, who in events:
        tokens, last = buckets.get(who, (capacity, now))
        tokens = min(capacity, tokens + (now - last) * rate)
        if tokens >= 1:
            tokens -= 1
            out.append([200, str(math.floor(tokens)), None])
        else:
            out.append([429, None, str(math.ceil((1 - tokens) / rate)) if rate > 0 else None])
        buckets[who] = (tokens, now)
    return out


RATE_SNIPPET = """
from gateway.app import Gateway
up = Upstream()
up.plan("*", {"headers": [["Cache-Control", "no-store"]]})
capacity, rate, events = args
gw = Gateway([{"name": "limited", "prefix": "/l", "upstream": up.url, "rate_limit": {"capacity": capacity, "refill_per_second": rate}},
              {"name": "free", "prefix": "/f", "upstream": up.url}])
result = []
for now, who in events:
    NOW[0] = now
    headers = [] if who.startswith("ip:") else [["X-Api-Key", who]]
    answer = call(gw, "GET", "/l/x", headers, client_ip=who[3:] if who.startswith("ip:") else "10.9.9.9")
    result.append([answer["status"], header(answer, "ratelimit-remaining"), header(answer, "retry-after")])
free = [call(gw, "GET", "/f/x", [["X-Api-Key", "k1"]]) for _ in range(capacity + 5)]
result.append([sorted({a["status"] for a in free}), [header(a, "ratelimit-remaining") for a in free][:1]])
"""


class RateLimitTests(Checks):
    def scripted(self, capacity, rate, events):
        got = run(RATE_SNIPPET, [capacity, rate, events])
        self.assertEqual(got[-1], [[200], [None]], "a route without rate_limit is never limited")
        for (now, who), actual, expected in zip(events, got, ref_bucket_run(capacity, rate, events)):
            self.assertEqual(actual, expected, f"at t={now} for {who}: [status, RateLimit-Remaining, Retry-After]")

    def test_random_clients(self):
        for _ in range(3):
            capacity, rate = RNG.choice([2, 3, 5]), RNG.choice([0.25, 0.5, 2, 4])
            clients = ["k1", "k2", "ip:10.0.0.1", "ip:10.0.0.2"]
            now, events = 2000.0, []
            for _ in range(60):
                now += RNG.choice([0, 0, 0, 0.25, 0.5, 1.75, 6])
                events.append((now, RNG.choice(clients)))
            self.scripted(capacity, rate, events)

    def test_refill_is_capped(self):
        self.scripted(3, 1, [(10.0, "a")] * 4 + [(1000.0, "a")] * 5 + [(1000.5, "a"), (1003.25, "a")])

    def test_no_refill(self):
        self.scripted(2, 0, [(10.0, "a"), (11.0, "a"), (500.0, "a"), (500.0, "b")])

    def test_concurrent_takers(self):
        got = run("""
from gateway.ratelimit import RateLimiter
limiter = RateLimiter()
route = {"name": "r", "rate_limit": {"capacity": 300, "refill_per_second": 0}}
allowed, lock = [], threading.Lock()
def take():
    for _ in range(60):
        ok, _ = limiter.check(route, Request("GET", "/x", "", [("X-Api-Key", "shared")]))
        with lock:
            allowed.append(ok)
threads = [threading.Thread(target=take) for _ in range(8)]
for t in threads: t.start()
for t in threads: t.join()
result = sum(allowed)
""", threads=True)
        self.assertEqual(got, 300, "8 threads at once must take exactly the 300 tokens of the bucket")


# --- milestone 5: telemetry --------------------------------------------------------------


def ref_page(requests, cache, upstream):
    lines = ["# HELP gateway_requests_total Requests answered, by route and status code.",
             "# TYPE gateway_requests_total counter"]
    lines += [f'gateway_requests_total{{route="{r}",code="{c}"}} {n}' for (r, c), n in sorted(requests.items())]
    lines += ["# HELP gateway_cache_total Cache lookups, by route and result.", "# TYPE gateway_cache_total counter"]
    order = ("hit", "miss", "revalidated")
    lines += [f'gateway_cache_total{{route="{r}",result="{x}"}} {n}'
              for (r, x), n in sorted(cache.items(), key=lambda item: (item[0][0], order.index(item[0][1])))]
    lines += ["# HELP gateway_upstream_requests_total Requests sent upstream, by route.",
              "# TYPE gateway_upstream_requests_total counter"]
    lines += [f'gateway_upstream_requests_total{{route="{r}"}} {n}' for r, n in sorted(upstream.items())]
    return "".join(line + "\n" for line in lines)


class TelemetryTests(Checks):
    def test_page_after_traffic(self):
        plan = []
        for _ in range(70):
            plan.append([RNG.choice(["GET", "GET", "GET", "POST"]),
                         RNG.choice(["/b/one", "/b/two?x=1", "/a/one", "/a/slow", "/nowhere", "/a/one"]),
                         RNG.choice([0, 0, 0.5, 30]), RNG.choice(["k1", "k2"])])
        got = run("""
from gateway.app import Gateway
a, b = Upstream(), Upstream()
a.plan("*", {"headers": [["Cache-Control", "max-age=20"], ["ETag", '"a"']]}, {"status": 304}, {"status": 500, "body": "x"})
b.plan("*", {"headers": [["Cache-Control", "no-store"]], "status": 201})
gw = Gateway([{"name": "beta", "prefix": "/b", "upstream": b.url, "rate_limit": {"capacity": 4, "refill_per_second": 0.5}},
              {"name": "alpha", "prefix": "/a", "upstream": a.url}])
seen = []
for method, url, step, key in args:
    NOW[0] += step
    answer = call(gw, method, url, [["X-Api-Key", key]])
    seen.append([url, answer["status"], header(answer, "x-cache")])
page = call(gw, "GET", "/metrics")["body"]
result = {"seen": seen, "upstream": {"alpha": a.count(), "beta": b.count()}, "page": page,
          "page again": call(gw, "GET", "/metrics")["body"]}
""", plan)
        requests, cache = {}, {}
        for url, status, xcache in got["seen"]:
            route = "alpha" if url.startswith("/a") else "beta" if url.startswith("/b") else "none"
            requests[(route, status)] = requests.get((route, status), 0) + 1
            if xcache:
                key = (route, xcache.lower())
                cache[key] = cache.get(key, 0) + 1
        upstream = {r: n for r, n in got["upstream"].items() if n}
        expected = ref_page(requests, cache, upstream)
        self.assertEqual(got["page"].splitlines(), expected.splitlines(), "the /metrics page is wrong")
        self.assertEqual(got["page"], expected, "every line of /metrics ends with a line break")
        self.assertEqual(got["page again"], expected, "/metrics must not count itself")

    def test_counts_under_load(self):
        got = run("""
from gateway.telemetry import Telemetry
t = Telemetry()
def work(n):
    for i in range(400):
        t.request("r%d" % (i % 3), 200 if i % 4 else 503)
        t.cache("r%d" % (i % 3), ("hit", "miss", "revalidated")[i % 3])
        t.upstream("r%d" % (i % 3))
threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
for th in threads: th.start()
for th in threads: th.join()
t.request(None, 404)
result = t.render()
""", threads=True)
        requests, cache, upstream = {}, {}, {}
        for _ in range(8):
            for i in range(400):
                r = f"r{i % 3}"
                requests[(r, 200 if i % 4 else 503)] = requests.get((r, 200 if i % 4 else 503), 0) + 1
                key = (r, ("hit", "miss", "revalidated")[i % 3])
                cache[key] = cache.get(key, 0) + 1
                upstream[r] = upstream.get(r, 0) + 1
        requests[("none", 404)] = 1
        self.assertEqual(got.splitlines(), ref_page(requests, cache, upstream).splitlines(), "counts were lost or the page is wrong")


# --- reward ------------------------------------------------------------------------------

GROUPS = {"routing": RoutingTests, "caching": CachingTests, "coalescing": CoalescingTests,
          "ratelimit": RateLimitTests, "telemetry": TelemetryTests}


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
