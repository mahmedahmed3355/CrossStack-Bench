"""Training jobs in Redis. See docs/JOBS.md."""

import json
import time
import uuid

import redis

from foundry.config import settings

client = redis.Redis(
    host=settings.redis_host, port=settings.redis_port, decode_responses=True
)

FINISHED = ("succeeded", "failed", "cancelled")


def _key(job_id: str) -> str:
    return f"job:{job_id}"


def _public(job: dict) -> dict:
    return {
        "id": job["id"],
        "name": job["name"],
        "state": job["state"],
        "priority": job["priority"],
        "attempts": job["attempts"],
        "max_attempts": job["max_attempts"],
        "error": job["error"],
        "result": job["result"],
        "version": job["version"],
    }


def load(job_id: str) -> dict | None:
    raw = client.get(_key(job_id))
    return json.loads(raw) if raw else None


def store(job: dict) -> None:
    client.set(_key(job["id"]), json.dumps(job))


def submit(name: str, config: dict, priority: int, max_attempts: int) -> dict:
    job = {
        "id": uuid.uuid4().hex,
        "name": name,
        "config": config,
        "priority": priority,
        "max_attempts": max_attempts,
        "state": "queued",
        "attempts": 0,
        "error": None,
        "result": None,
        "version": None,
        "created_at": time.time(),
    }
    store(job)
    client.lpush("jobs:queue", job["id"])
    client.lpush("jobs:all", job["id"])
    return _public(job)


def get(job_id: str) -> dict | None:
    job = load(job_id)
    return _public(job) if job else None


def listing(state: str | None, limit: int) -> list[dict]:
    jobs = [get(job_id) for job_id in client.lrange("jobs:all", 0, limit - 1)]
    return [job for job in jobs if state is None or job["state"] == state]


def take(timeout: float) -> dict | None:
    """Wait for the next job and mark it as running."""
    item = client.brpop("jobs:queue", timeout=timeout)
    if item is None:
        return None
    job = load(item[1])
    job["state"] = "running"
    job["attempts"] += 1
    store(job)
    return job
