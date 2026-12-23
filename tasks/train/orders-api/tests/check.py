# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for orders-api, one unittest group per milestone.

The code under /app belongs to the agent, so it never runs inside this process: it runs as
uid 1000 in a child process, and everything owned by that uid is killed between groups and
before the reward is written.
"""

import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from fractions import Fraction
from pathlib import Path

import redis

APP = Path("/app")
TESTS = Path(__file__).resolve().parent
REWARD_FILE = Path("/logs/verifier/reward.json")
AGENT_UID = 1000
CACHE_TEST_PORT = 6399
CURRENCIES = ("USD", "EUR", "GBP", "EGP")

CASES = json.loads((TESTS / "cases.json").read_text())


# --- reference ---------------------------------------------------------------------------

TAX = Fraction(14, 100)
RATES = {
    "USD": Fraction(1),
    "EUR": Fraction("0.92"),
    "GBP": Fraction("0.79"),
    "EGP": Fraction("48.50"),
}


def reference_total(order, currency):
    """The total from SPEC.md, in exact fractions, independent of any code in /app."""
    subtotal = sum(Fraction(i["unit_price"]) * i["quantity"] for i in order["items"])
    coupon = order.get("coupon")
    if coupon and coupon["type"] == "percent":
        subtotal -= subtotal * Fraction(coupon["value"]) / 100
    elif coupon:
        subtotal -= min(Fraction(coupon["value"]), subtotal)
    exact = subtotal * (1 + TAX) * RATES[currency]
    cents = (exact * 100 + Fraction(1, 2)).__floor__()
    return f"{cents // 100}.{cents % 100:02d}"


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


def agent_env(workdir, **extra):
    return {
        "PATH": "/usr/local/bin:/usr/local/sbin:/usr/bin:/usr/sbin:/bin:/sbin",
        "HOME": str(workdir),
        "LANG": "C.UTF-8",
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONWARNINGS": "ignore",
        **extra,
    }


def as_agent(workdir, **extra):
    """Popen arguments that run a command as uid 1000 in /app with a clean environment."""
    return dict(
        cwd=APP,
        env=agent_env(workdir, **extra),
        user=AGENT_UID,
        group=AGENT_UID,
        extra_groups=[],
        start_new_session=True,
    )


def wait_for(condition, timeout, interval=0.1):
    deadline = time.monotonic() + timeout
    while True:
        if condition():
            return True
        if time.monotonic() > deadline:
            return False
        time.sleep(interval)


def answers_ping(port):
    client = redis.Redis(host="127.0.0.1", port=port, socket_timeout=1)
    try:
        return client.ping()
    except redis.RedisError:
        return False
    finally:
        client.close()


def start_redis(port, workdir):
    subprocess.Popen(
        ["redis-server", "--port", str(port), "--bind", "127.0.0.1", "--save", "",
         "--appendonly", "no", "--dir", str(workdir)],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        **as_agent(workdir),
    )
    if not wait_for(lambda: answers_ping(port), 10):
        raise RuntimeError(f"the test Redis did not start on port {port}")


# Runs in the child: answers one JSON request per line, through FastAPI's TestClient.
CLIENT_SOURCE = """
import json, os, sys
replies = os.fdopen(os.dup(1), "w")
os.dup2(2, 1)
from fastapi.testclient import TestClient
from orders.main import app
client = TestClient(app, raise_server_exceptions=False)
for line in sys.stdin:
    method, path, body = json.loads(line)
    response = client.request(method, path, json=body)
    try:
        payload = response.json()
    except ValueError:
        payload = None
    replies.write(json.dumps([response.status_code, payload]) + "\\n")
    replies.flush()
"""


class Service:
    """The app in a child process, driven through TestClient."""

    def __init__(self, workdir, orders_file, *, cached):
        self.proc = subprocess.Popen(
            ["python3", "-c", CLIENT_SOURCE],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            **as_agent(
                workdir,
                ORDERS_DATA=str(orders_file),
                CACHE_ENABLED="1" if cached else "0",
                REDIS_HOST="127.0.0.1",
                REDIS_PORT=str(CACHE_TEST_PORT),
            ),
        )

    def request(self, method, path, body=None):
        timer = threading.Timer(30, self.proc.kill)
        timer.start()
        try:
            self.proc.stdin.write(json.dumps([method, path, body]) + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
        except BrokenPipeError:
            line = ""
        finally:
            timer.cancel()
        if not line:
            raise AssertionError(f"the app crashed or hung on {method} {path}")
        return json.loads(line)

    def total(self, order_id, currency):
        path = f"/orders/{order_id}?currency={currency}"
        status, body = self.request("GET", path)
        if status != 200:
            raise AssertionError(f"GET {path} returned {status}: {body}")
        return body["total"]

    def close(self):
        self.proc.kill()
        self.proc.wait()
        self.proc.stdin.close()
        self.proc.stdout.close()


class MilestoneTests(unittest.TestCase):
    """A scratch directory that uid 1000 can use, and no leftovers from other tests."""

    def setUp(self):
        kill_agent_processes()
        self.workdir = Path(tempfile.mkdtemp(prefix="orders-check-"))
        os.chown(self.workdir, AGENT_UID, AGENT_UID)
        self.addCleanup(shutil.rmtree, self.workdir, ignore_errors=True)
        self.addCleanup(kill_agent_processes)

    def service(self, orders, *, cached):
        orders_file = self.workdir / "orders.json"
        orders_file.write_text(json.dumps(orders))
        orders_file.chmod(0o644)
        service = Service(self.workdir, orders_file, cached=cached)
        self.addCleanup(service.close)
        return service


# --- milestone 1: api --------------------------------------------------------------------


class ApiTests(MilestoneTests):
    def test_totals(self):
        service = self.service(CASES["pricing_orders"], cached=False)
        for order in CASES["pricing_orders"]:
            for currency in CURRENCIES:
                with self.subTest(order=order["id"], currency=currency):
                    self.assertEqual(
                        service.total(order["id"], currency),
                        reference_total(order, currency),
                    )

    def test_total_after_update(self):
        service = self.service(CASES["pricing_orders"], cached=False)
        update = dict(CASES["pricing_update"])
        order_id = update.pop("id")
        status, _ = service.request("PUT", f"/orders/{order_id}", update)
        self.assertEqual(status, 200)
        self.assertEqual(service.total(order_id, "USD"), reference_total(update, "USD"))

    def test_errors(self):
        service = self.service(CASES["pricing_orders"], cached=False)
        known = CASES["pricing_orders"][0]["id"]
        self.assertEqual(service.request("GET", "/orders/999999")[0], 404)
        self.assertEqual(service.request("GET", f"/orders/{known}?currency=XXX")[0], 400)


# --- milestone 2: cache ------------------------------------------------------------------


class CacheTests(MilestoneTests):
    """The service with the cache on against itself with the cache off.

    No expected totals here, so this group does not depend on the api milestone.
    """

    def setUp(self):
        super().setUp()
        start_redis(CACHE_TEST_PORT, self.workdir)
        self.redis = redis.Redis(
            host="127.0.0.1", port=CACHE_TEST_PORT, decode_responses=True
        )
        self.addCleanup(self.redis.close)
        self.cached = self.service(CASES["cache_orders"], cached=True)
        self.plain = self.service(CASES["cache_orders"], cached=False)
        self.first, self.second = (order["id"] for order in CASES["cache_orders"])

    def test_update_is_visible_in_every_currency(self):
        before = {c: self.cached.total(self.first, c) for c in CURRENCIES}
        for service in (self.cached, self.plain):
            status, _ = service.request(
                "PUT", f"/orders/{self.first}", CASES["cache_update"]
            )
            self.assertEqual(status, 200)
        for currency in CURRENCIES:
            with self.subTest(currency=currency):
                after = self.cached.total(self.first, currency)
                self.assertNotEqual(after, before[currency])
                self.assertEqual(after, self.plain.total(self.first, currency))

    def test_currencies_do_not_share_a_total(self):
        for order_id in (self.first, self.second):
            totals = [self.cached.total(order_id, c) for c in CURRENCIES]
            self.assertEqual(totals, [self.plain.total(order_id, c) for c in CURRENCIES])
            self.assertEqual(len(set(totals)), len(CURRENCIES))

    def test_key_value_and_ttl(self):
        for currency in ("USD", "EUR"):
            with self.subTest(currency=currency):
                total = self.cached.total(self.first, currency)
                key = f"order:{self.first}:{currency}"
                self.assertEqual(self.redis.get(key), total)
                ttl = self.redis.ttl(key)
                self.assertTrue(1 <= ttl <= 300, f"TTL of {key} is {ttl}")

    def test_total_is_served_from_the_cache(self):
        self.redis.set(f"order:{self.second}:EUR", "987654.32", ex=300)
        self.assertEqual(self.cached.total(self.second, "EUR"), "987654.32")


# --- milestone 3: deploy -----------------------------------------------------------------


def read_env_file(path):
    values = {}
    for line in path.read_text().splitlines():
        line = line.strip().removeprefix("export ")
        if line and not line.startswith("#") and "=" in line:
            name, value = line.split("=", 1)
            values[name.strip()] = value.split(" #")[0].strip().strip("\"'")
    return values


def http_get(url):
    """Status and JSON body, or (None, None) when nothing answers."""
    try:
        with urllib.request.urlopen(url, timeout=6) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as error:
        with error:
            status, body = error.code, error.read()
    except OSError:
        return None, None
    try:
        return status, json.loads(body)
    except ValueError:
        return status, None


class DeployTests(MilestoneTests):
    REDIS_DELAY = 4   # seconds before Redis starts, like on a busy host
    DOWN_TIMEOUT = 8  # SPEC.md says 5; the rest is slack for a loaded verifier

    def restore_orders(self):
        source = self.workdir / "orders.json"
        source.write_text((TESTS / "orders.json").read_text())
        source.chmod(0o644)
        subprocess.run(
            ["cp", "--remove-destination", str(source), str(APP / "data/orders.json")],
            check=True, **as_agent(self.workdir),
        )
        return json.loads(source.read_text())

    def slow_redis_path(self):
        bin_dir = self.workdir / "bin"
        bin_dir.mkdir()
        wrapper = bin_dir / "redis-server"
        wrapper.write_text(
            f'#!/bin/sh\nsleep {self.REDIS_DELAY}\nexec {shutil.which("redis-server")} "$@"\n'
        )
        wrapper.chmod(0o755)
        return f"{bin_dir}:{agent_env(self.workdir)['PATH']}"

    def test_launch_and_health(self):
        orders = self.restore_orders()
        settings = read_env_file(APP / "deploy/service.env")
        base = f"http://127.0.0.1:{int(settings['APP_PORT'])}"
        redis_port = int(settings["REDIS_PORT"])

        def health_is(status):
            return lambda: http_get(f"{base}/healthz")[0] == status

        with open(self.workdir / "start.log", "wb") as log:
            subprocess.Popen(
                ["bash", str(APP / "deploy/start.sh")],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                **as_agent(self.workdir, PATH=self.slow_redis_path()),
            )
        self.assertTrue(
            wait_for(health_is(200), 20),
            "/healthz did not return 200 within 20 seconds of start.sh:\n"
            + (self.workdir / "start.log").read_text(errors="replace")[-2000:],
        )
        self.assertTrue(answers_ping(redis_port), "no Redis on REDIS_PORT")

        # The real app must be behind the port, not a stand-in that only answers /healthz.
        plain = self.service(orders, cached=False)
        for order in orders[:5]:
            for currency in ("USD", "EUR"):
                # One currency per order: a shared cache key is the cache group's business.
                if (order["id"] % 2 == 0) != (currency == "USD"):
                    continue
                status, body = http_get(f"{base}/orders/{order['id']}?currency={currency}")
                self.assertEqual(status, 200)
                self.assertEqual(body["total"], plain.total(order["id"], currency))

        subprocess.run(
            ["redis-cli", "-p", str(redis_port), "shutdown", "nosave"],
            timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.assertTrue(
            wait_for(health_is(503), self.DOWN_TIMEOUT),
            "/healthz did not return 503 with Redis down",
        )

        start_redis(redis_port, self.workdir)
        self.assertTrue(
            wait_for(health_is(200), 10), "/healthz did not recover after Redis came back"
        )


# --- reward ------------------------------------------------------------------------------

GROUPS = {"api": ApiTests, "cache": CacheTests, "deploy": DeployTests}


def write_rewards(rewards):
    # Replace, never write through: uid 1000 may have left a link at this path.
    fresh = REWARD_FILE.with_suffix(".tmp")
    fresh.unlink(missing_ok=True)
    fresh.write_text(json.dumps(rewards))
    os.replace(fresh, REWARD_FILE)


def main():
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
