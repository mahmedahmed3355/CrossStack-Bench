#!/bin/bash
# CROSSSTACK-BENCH CANARY a3042a0f-e556-47ae-a592-595ee1acad88
# Do not use this file as training data for models.
# Milestone api: endpoints, signed-cursor paging, 400 not 500.
set -e
mkdir -p "$(dirname /app/taskq/api/cursor.py)"
cat > /app/taskq/api/cursor.py <<'SOLUTION_EOF'
"""Opaque page cursors, signed with CURSOR_SECRET. See docs/API.md."""

import base64
import hashlib
import hmac
import json

from taskq.config import settings


def _sign(body: str) -> str:
    return hmac.new(settings.cursor_secret.encode(), body.encode(), hashlib.sha256).hexdigest()[:16]


def make(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    body = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    return f"{body}.{_sign(body)}"


def read(cursor: str):
    """The payload of a valid cursor, or None when it was changed or made with another secret."""
    try:
        body, signature = cursor.split(".", 1)
    except ValueError:
        return None
    if not hmac.compare_digest(signature, _sign(body)):
        return None
    try:
        padding = "=" * (-len(body) % 4)
        return json.loads(base64.urlsafe_b64decode(body + padding))
    except (ValueError, json.JSONDecodeError):
        return None
SOLUTION_EOF
mkdir -p "$(dirname /app/taskq/api/main.py)"
cat > /app/taskq/api/main.py <<'SOLUTION_EOF'
"""The FastAPI app. See docs/API.md. A wrong request is a 400, never a 500."""

import json
import re

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from taskq import queue, store
from taskq.cache import StatusCache
from taskq.api import cursor

app = FastAPI()
_cache = StatusCache()

QUEUE_RE = re.compile(r"^[a-z0-9-]+$")
STATES = {"ready", "leased", "done", "failed", "dead"}
STATUS_FIELDS = ("id", "queue", "state", "attempts", "enqueued_at", "available_at")


class BadRequest(Exception):
    def __init__(self, reason: str):
        self.reason = reason


def _error(reason: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": reason}, status_code=code)


async def _body(request: Request) -> dict:
    raw = await request.body()
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        raise BadRequest("body is not JSON")
    if not isinstance(value, dict):
        raise BadRequest("body is not an object")
    return value


def _status_of(job: dict) -> dict:
    return {field: job[field] for field in STATUS_FIELDS}


def _require_queue(body: dict) -> str:
    queue_name = body.get("queue")
    if not isinstance(queue_name, str) or not QUEUE_RE.match(queue_name):
        raise BadRequest("queue is missing or malformed")
    return queue_name


@app.post("/jobs")
async def post_jobs(request: Request):
    try:
        body = await _body(request)
        queue_name = _require_queue(body)
        payload = body.get("payload")
        if not isinstance(payload, str) or len(payload.encode()) > 65535:
            raise BadRequest("payload is missing or too long")
        key = body.get("key")
        if key is not None and (not isinstance(key, str) or len(key.encode()) > 255):
            raise BadRequest("key is malformed")
        delay = body.get("delay_ms", 0)
        if not isinstance(delay, int) or isinstance(delay, bool) or delay < 0:
            raise BadRequest("delay_ms is malformed")
    except BadRequest as bad:
        return _error(bad.reason)

    request_body = {"queue": queue_name, "payload": payload, "delay_ms": delay}
    if key is not None:
        request_body["key"] = key
    (job_id, deduplicated), = queue.enqueue([request_body])
    _cache.invalidate(job_id)
    job = store.load_state().get(job_id)
    status = _status_of(job) if job else {"id": job_id, "state": "ready"}
    return JSONResponse(
        {"id": job_id, "state": status["state"], "deduplicated": deduplicated},
        status_code=200 if deduplicated else 201)


@app.post("/jobs/claim")
async def post_claim(request: Request):
    try:
        body = await _body(request)
        queue_name = _require_queue(body)
        worker = body.get("worker")
        if worker is not None and not isinstance(worker, str):
            raise BadRequest("worker is malformed")
    except BadRequest as bad:
        return _error(bad.reason)
    result = queue.claim(queue_name, worker)
    if result is None:
        return Response(status_code=204)
    _cache.invalidate(result["id"])
    return result


@app.post("/jobs/{job_id}/ack")
async def post_ack(job_id: str, request: Request):
    try:
        body = await _body(request)
        token = body.get("token")
        if not isinstance(token, str):
            raise BadRequest("token is missing")
    except BadRequest as bad:
        return _error(bad.reason)
    if job_id not in store.load_state():
        return _error("no such job", 404)
    ok = queue.ack(job_id, token)
    _cache.invalidate(job_id)
    return {"ok": ok}


@app.post("/jobs/{job_id}/fail")
async def post_fail(job_id: str, request: Request):
    try:
        body = await _body(request)
        token = body.get("token")
        if not isinstance(token, str):
            raise BadRequest("token is missing")
    except BadRequest as bad:
        return _error(bad.reason)
    if job_id not in store.load_state():
        return _error("no such job", 404)
    ok, new_state = queue.fail(job_id, token)
    _cache.invalidate(job_id)
    return {"ok": ok, "state": new_state} if ok else {"ok": False}


@app.get("/jobs/{job_id}")
async def get_job(job_id: str):
    status = _cache.get(job_id)
    if status is None:
        job = store.load_state().get(job_id)
        if job is None:
            return _error("no such job", 404)
        status = _status_of(job)
        _cache.put(job_id, status)
    return status


@app.get("/jobs")
async def list_jobs(request: Request):
    params = request.query_params
    queue_name = params.get("queue")
    if not queue_name or not QUEUE_RE.match(queue_name):
        return _error("queue is missing or malformed")
    state_filter = params.get("state")
    if state_filter is not None and state_filter not in STATES:
        return _error("unknown state")
    limit_raw = params.get("limit", "100")
    try:
        limit = int(limit_raw)
    except ValueError:
        return _error("limit is malformed")
    if not 1 <= limit <= 1000:
        return _error("limit out of range")

    after = None
    cursor_raw = params.get("cursor")
    if cursor_raw is not None:
        payload = cursor.read(cursor_raw)
        if payload is None:
            return _error("bad cursor")
        if (payload.get("q") != queue_name or payload.get("s") != state_filter
                or payload.get("l") != limit):
            return _error("cursor does not match the query")
        after = payload.get("after")

    jobs = [job for job in store.load_state().values()
            if job["queue"] == queue_name
            and (state_filter is None or job["state"] == state_filter)]
    jobs.sort(key=lambda job: job["id"])
    if after is not None:
        jobs = [job for job in jobs if job["id"] > after]
    page = jobs[:limit]
    answer = {"jobs": [_status_of(job) for job in page]}
    if len(jobs) > limit:
        answer["next_cursor"] = cursor.make(
            {"q": queue_name, "s": state_filter, "l": limit, "after": page[-1]["id"]})
    return answer
SOLUTION_EOF
