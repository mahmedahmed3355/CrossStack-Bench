#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone telemetry: Prometheus format, JSON logs with ids and without secrets, alert rules.
set -e

cat > /app/ledger/telemetry/logs.py <<'SOLUTION_EOF'
"""Log output of the service: one JSON object per line. See docs/TELEMETRY.md."""

import json
import logging
import re
import sys
import traceback
from contextvars import ContextVar
from datetime import UTC, datetime

logger = logging.getLogger("ledger")

# request_id, trace_id and span_id of the request that is being handled
context: ContextVar[dict] = ContextVar("request", default={})

REDACTED = "[redacted]"
SECRET_NAMES = {"token", "password", "secret", "api_key", "card"}
GROUPS = re.compile(r"[0-9]+(?:[ -][0-9]+)*")
DIGITS = re.compile(r"[0-9]+")


def passes_luhn(digits: str) -> bool:
    total = 0
    for index, digit in enumerate(reversed(digits)):
        value = int(digit) * (1 + index % 2)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def _redact_groups(match: re.Match) -> str:
    """Replace every sequence of whole groups that is a card number, the longest first."""
    text = match[0]
    groups = list(DIGITS.finditer(text))
    result = []
    position = first = 0
    while first < len(groups):
        for last in range(len(groups) - 1, first - 1, -1):
            digits = "".join(group[0] for group in groups[first:last + 1])
            if 13 <= len(digits) <= 19 and passes_luhn(digits):
                result += [text[position:groups[first].start()], REDACTED]
                position = groups[last].end()
                first = last
                break
        first += 1
    return "".join([*result, text[position:]])


def redact(value):
    """The value with all card numbers in its texts replaced."""
    if isinstance(value, str):
        return GROUPS.sub(_redact_groups, value)
    if isinstance(value, dict):
        return {redact(str(key)): redact(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    return value


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        moment = datetime.fromtimestamp(record.created, UTC)
        entry = {"level": record.levelname.lower(), "event": record.getMessage()}
        entry |= getattr(record, "fields", {})
        if record.exc_info and record.exc_info[0]:
            kind, error, _ = record.exc_info
            entry["error"] = f"{kind.__name__}: {error}"
            entry["stack"] = "".join(traceback.format_exception(*record.exc_info))
        timestamp = moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        return json.dumps({"ts": timestamp, **redact(entry), **context.get()}, default=str)


def configure() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    logger.propagate = False
SOLUTION_EOF

cat > /app/ledger/telemetry/metrics.py <<'SOLUTION_EOF'
"""Metrics of the service, in the Prometheus text format. See docs/TELEMETRY.md."""

import sqlite3
import threading
from bisect import bisect_left
from collections import defaultdict

from ledger.config import settings
from ledger.log import Log

BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)
METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}

_lock = threading.Lock()
_requests: dict[tuple, int] = defaultdict(int)
_durations: dict[tuple, list] = {}     # labels -> [count per bucket, the last one is +Inf], sum


def observe(method: str, route: str, status: int, seconds: float) -> None:
    method = method if method in METHODS else "other"
    with _lock:
        _requests[method, route, status] += 1
        counts, total = _durations.get((method, route), ([0] * (len(BUCKETS) + 1), 0.0))
        counts[bisect_left(BUCKETS, seconds)] += 1
        _durations[method, route] = [counts, total + seconds]


def escape(value) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class Page:
    def __init__(self):
        self.lines = []

    def metric(self, name: str, kind: str, text: str) -> None:
        self.lines += [f"# HELP {name} {text}", f"# TYPE {name} {kind}"]

    def sample(self, name: str, value, **labels) -> None:
        text = ",".join(f'{label}="{escape(value)}"' for label, value in labels.items())
        self.lines.append(f"{name}{{{text}}} {value}" if labels else f"{name} {value}")

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


def replica_state() -> tuple[dict[int, int], int]:
    """Next offset of every partition of `changes`, and the number of dead letters."""
    try:
        db = sqlite3.connect(f"file:{settings.replica_db}?mode=ro", uri=True, timeout=1)
    except sqlite3.Error:
        return {}, 0
    offsets, dead = {}, 0
    try:
        offsets = dict(db.execute(
            "SELECT partition, next_offset FROM offsets WHERE topic = 'changes'"))
        dead = db.execute("SELECT count(*) FROM dead_letters").fetchone()[0]
    except sqlite3.Error:
        pass
    finally:
        db.close()
    return offsets, dead


def render() -> str:
    with _lock:
        requests = sorted(_requests.items())
        durations = sorted((key, (list(counts), total)) for key, (counts, total) in _durations.items())
    page = Page()
    page.metric("http_requests_total", "counter", "Finished HTTP requests.")
    for (method, route, status), count in requests:
        page.sample("http_requests_total", count, method=method, route=route, status=status)

    name = "http_request_duration_seconds"
    page.metric(name, "histogram", "Duration of HTTP requests.")
    for (method, route), (counts, total) in durations:
        running = 0
        for bound, count in zip((*BUCKETS, "+Inf"), counts):
            running += count
            page.sample(f"{name}_bucket", running, method=method, route=route, le=bound)
        page.sample(f"{name}_sum", total, method=method, route=route)
        page.sample(f"{name}_count", running, method=method, route=route)

    log = Log()
    offsets, dead = replica_state()
    ends = {}
    page.metric("log_end_offset", "gauge", "Offset that the next record of a partition gets.")
    for topic in log.topics():
        for partition in range(log.partitions(topic)):
            ends[topic, partition] = end = log.end_offset(topic, partition)
            page.sample("log_end_offset", end, topic=topic, partition=partition)
    page.metric("replica_lag", "gauge", "Records of the topic changes that the replica did not read.")
    for (topic, partition), end in ends.items():
        if topic == "changes":
            read = max(offsets.get(partition, 0), log.start_offset(topic, partition))
            page.sample("replica_lag", max(end - read, 0), partition=partition)
    page.metric("replica_dead_letters", "gauge", "Events that the replica could not apply.")
    page.sample("replica_dead_letters", dead)
    return page.text()
SOLUTION_EOF

cat > /app/ledger/telemetry/http.py <<'SOLUTION_EOF'
"""Request logs, tracing and the /metrics route. See docs/TELEMETRY.md."""

import json
import logging
import re
import secrets
import time
from urllib.parse import parse_qsl

from fastapi import FastAPI
from fastapi.responses import Response
from starlette.datastructures import Headers, MutableHeaders

from ledger.telemetry import metrics
from ledger.telemetry.logs import REDACTED, SECRET_NAMES, configure, context, logger

REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
TRACEPARENT = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})")
QUIET = {"/metrics", "/healthz"}


def continue_trace(header: str | None) -> tuple[str, str]:
    """Trace id and flags."""
    match = TRACEPARENT.fullmatch(header or "")
    if match and int(match[1], 16) and int(match[2], 16):
        return match[1], match[3]
    return secrets.token_hex(16), "01"


def visible_query(raw: bytes) -> dict[str, str]:
    pairs = parse_qsl(raw.decode("latin-1"), keep_blank_values=True, errors="replace")
    return {name: REDACTED if name.lower() in SECRET_NAMES else value for name, value in pairs}


class TelemetryMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        headers = Headers(scope=scope)
        request_id = headers.get("x-request-id", "")
        if not REQUEST_ID.fullmatch(request_id):
            request_id = secrets.token_hex(16)
        trace_id, flags = continue_trace(headers.get("traceparent"))
        span_id = secrets.token_hex(8)
        status = None

        async def send_with_ids(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                outgoing = MutableHeaders(scope=message)
                outgoing["X-Request-Id"] = request_id
                outgoing["traceparent"] = f"00-{trace_id}-{span_id}-{flags}"
            await send(message)

        token = context.set({"request_id": request_id, "trace_id": trace_id, "span_id": span_id})
        failure = None
        try:
            try:
                await self.app(scope, receive, send_with_ids)
            except Exception as error:
                failure = error
                if status is None:
                    body = {"detail": "internal error", "request_id": request_id}
                    response = Response(json.dumps(body), 500, media_type="application/json")
                    await response(scope, receive, send_with_ids)
                status = 500
            self.record(scope, status or 500, time.perf_counter() - started, failure)
        finally:
            context.reset(token)

    @staticmethod
    def record(scope, status: int, seconds: float, failure: Exception | None) -> None:
        route = getattr(scope.get("route"), "path", "unmatched")
        metrics.observe(scope["method"], route, status, seconds)
        if route in QUIET:
            return
        level = logging.INFO
        if status >= 400:
            level = logging.ERROR if status >= 500 else logging.WARNING
        fields = {
            "method": scope["method"],
            "route": route,
            "path": scope["path"],
            "query": visible_query(scope["query_string"]),
            "status": status,
            "duration_ms": round(seconds * 1000, 3),
        }
        logger.log(level, "request", extra={"fields": fields}, exc_info=failure)


def install(app: FastAPI) -> None:
    configure()
    app.add_middleware(TelemetryMiddleware)

    @app.get("/metrics")
    def show_metrics():
        content_type = "text/plain; version=0.0.4; charset=utf-8"
        return Response(metrics.render(), headers={"Content-Type": content_type})
SOLUTION_EOF

cat > /app/ledger/alerts.py <<'SOLUTION_EOF'
"""Evaluates alert rules over recorded samples. See docs/TELEMETRY.md."""

import argparse
import json
import operator
import sys
from collections import defaultdict

OPERATORS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}


def label_key(labels: dict) -> str:
    return json.dumps(labels, sort_keys=True)


def newest(points: list[tuple[int, float]]) -> float | None:
    return points[-1][1] if points else None


def rate(points: list[tuple[int, float]]) -> float | None:
    if not points or points[0][0] == points[-1][0]:
        return None
    increase = 0
    for (_, before), (_, after) in zip(points, points[1:]):
        increase += after - before if after >= before else after
    return increase / (points[-1][0] - points[0][0])


class Alert:
    """The state of one alert, from evaluation to evaluation."""

    def __init__(self, rule: dict):
        self.wait = rule.get("for", 0)
        self.keep = rule.get("keep_firing_for", 0)
        self.firing = False
        self.since = None              # when the condition became true, while pending
        self.false_since = None        # when it became false, while firing

    def update(self, now: int, condition: bool) -> str | None:
        """The new state to report, if there is one."""
        if self.firing:
            if condition:
                self.false_since = None
                return None
            if self.false_since is None:
                self.false_since = now
            if now - self.false_since < self.keep:
                return None
            self.firing, self.since, self.false_since = False, None, None
            return "resolved"
        if not condition:
            self.since = None
            return None
        new = self.since is None
        if new:
            self.since = now
        if now - self.since >= self.wait:
            self.firing = True
            return "firing"
        return "pending" if new else None


def evaluate(rules: list[dict], samples: list[dict], every: int) -> list[dict]:
    """The changes of state of all alerts, in order."""
    if not samples:
        return []
    series = defaultdict(list)         # (metric, labels as text) -> [(time, value)]
    labels_of = {}
    alerts = {}
    changes = []
    position = 0
    for now in range(samples[0]["time"], samples[-1]["time"] + 1, every):
        while position < len(samples) and samples[position]["time"] <= now:
            sample = samples[position]
            key = sample["metric"], label_key(sample["labels"])
            series[key].append((sample["time"], sample["value"]))
            labels_of[key] = sample["labels"]
            position += 1

        found = []
        for number, rule in enumerate(rules):
            wanted = rule.get("labels", {})
            windows = {
                key: [p for p in points if p[0] > now - rule["window"]]
                for key, points in series.items()
                if key[0] == rule["metric"] and wanted.items() <= labels_of[key].items()
            }
            if rule["kind"] == "absent":
                results = [(wanted, None, not any(windows.values()))]
            else:
                compute = newest if rule["kind"] == "value" else rate
                results = []
                for key, points in windows.items():
                    value = compute(points)
                    condition = value is not None and OPERATORS[rule["op"]](
                        value, rule["threshold"])
                    results.append((labels_of[key], value, condition))
            for labels, value, condition in results:
                alert = alerts.setdefault((number, label_key(labels)), Alert(rule))
                state = alert.update(now, condition)
                if state:
                    found.append({"time": now, "alert": rule["name"], "labels": labels,
                                  "state": state, "value": value})
        changes += sorted(found, key=lambda c: (c["alert"], label_key(c["labels"])))
    return changes


def main() -> int:
    parser = argparse.ArgumentParser(prog="ledger.alerts")
    parser.add_argument("--rules", required=True)
    parser.add_argument("--samples", required=True)
    parser.add_argument("--every", type=int, default=15)
    args = parser.parse_args()

    with open(args.rules) as f:
        rules = json.load(f)
    with open(args.samples) as f:
        samples = [json.loads(line) for line in f if line.strip()]
    for change in evaluate(rules, samples, args.every):
        print(json.dumps(change))
    return 0


if __name__ == "__main__":
    sys.exit(main())
SOLUTION_EOF
