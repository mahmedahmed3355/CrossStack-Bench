"""Finished reports in Redis."""

import json

import redis

from reports.config import REDIS_PORT

client = redis.Redis(host="127.0.0.1", port=REDIS_PORT, decode_responses=True)


def load(key: str) -> dict | None:
    raw = client.get(key)
    return json.loads(raw) if raw is not None else None


def save(key: str, report: dict) -> None:
    client.set(key, json.dumps(report))
