#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone keys: one key per report, whatever the order of the filters, and a TTL.
set -e

cat > /app/reports/keys.py <<'EOF'
"""The cache key of a report."""

import hashlib
import json


def report_key(region: str, currency: str, group_by: str, filters: dict[str, list[str]]) -> str:
    """The same key for the same report, and another one for every other report."""
    normal = {field: sorted(set(values)) for field, values in filters.items()}
    request = json.dumps([region, currency, group_by, normal], sort_keys=True)
    return f"report:{region}:{hashlib.sha256(request.encode()).hexdigest()}"
EOF

cat > /app/reports/store.py <<'EOF'
"""Finished reports in Redis."""

import json

import redis

from reports.config import REDIS_PORT

TTL_SECONDS = 300

client = redis.Redis(host="127.0.0.1", port=REDIS_PORT, decode_responses=True)


def load(key: str) -> dict | None:
    raw = client.get(key)
    return json.loads(raw) if raw is not None else None


def save(key: str, report: dict) -> None:
    client.set(key, json.dumps(report), ex=TTL_SECONDS)
EOF
