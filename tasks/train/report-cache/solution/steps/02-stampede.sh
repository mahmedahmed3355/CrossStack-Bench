#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone stampede: a lock per report that ends by itself.
set -e

cat > /app/reports/cache.py <<'EOF'
"""Reports through the cache. This is what the callers use."""

import time
import uuid

from reports import compute, invalidation, store
from reports.config import CACHE_ENABLED
from reports.keys import report_key

LOCK_SECONDS = 9          # longer than any report takes; the lock of a dead process ends after this
POLL_SECONDS = 0.05

# Delete the lock only if it is still ours.
_release = store.client.register_script(
    "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end"
)


def get_report(
    region: str,
    currency: str = "USD",
    group_by: str = "product",
    filters: dict[str, list[str]] | None = None,
) -> dict:
    filters = filters or {}
    if not CACHE_ENABLED:
        return compute.build_report(region, currency, group_by, filters)

    # The tag is read before the sales: if they change now, the result is stored under the old tag.
    key = f"{report_key(region, currency, group_by, filters)}:{invalidation.tag(region)}"
    lock, token = f"lock:{key}", uuid.uuid4().hex
    while (report := store.load(key)) is None:
        if not store.client.set(lock, token, nx=True, ex=LOCK_SECONDS):
            time.sleep(POLL_SECONDS)
            continue
        try:
            report = store.load(key)        # maybe it was finished just before we got the lock
            if report is None:
                report = compute.build_report(region, currency, group_by, filters)
                store.save(key, report)
            break
        finally:
            _release(keys=[lock], args=[token])
    return report
EOF
