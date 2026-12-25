#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone queue: atomic claim, visibility timeout, token-checked ack, dead-letter.
set -e
mkdir -p "$(dirname /app/taskq/queue.py)"
cat > /app/taskq/queue.py <<'SOLUTION_EOF'
"""Claiming, leases and retries, on top of the store. See docs/QUEUE.md.

A claim reads the claimable set and writes its `lease` under one store lock, so two claims never
take the same job. A `leased` job whose lease has expired is claimable again on its own.
"""

import argparse
import json
import sys

from taskq import keys, store
from taskq.clock import now_ms
from taskq.config import settings
from taskq.ids import new_id


def _claimable(job: dict, now: int) -> bool:
    if job["available_at"] > now:
        return False
    if job["state"] == "ready":
        return True
    return job["state"] == "leased" and job.get("lease_until", 0) <= now


def enqueue(requests):
    """Returns a list of (id, deduplicated) in the order of the requests."""
    results = []
    for request in requests:
        queue = request["queue"]
        payload = request["payload"]
        delay = int(request.get("delay_ms", 0))
        key = request.get("key")
        candidate = new_id()
        if key is not None:
            job_id, deduplicated = keys.reserve(queue, key, candidate)
            if deduplicated:
                results.append((job_id, True))
                continue
        else:
            job_id = candidate
        now = now_ms()
        event = {"type": "put", "id": job_id, "queue": queue, "payload": payload,
                 "enqueued_at": now, "available_at": now + delay}
        if key is not None:
            event["key"] = key
        store.append([event])
        results.append((job_id, False))
    return results


def claim(queue: str, worker: str | None = None):
    now = now_ms()
    with store._lock():
        state = store.load_state()
        claimable = [job for job in state.values() if job["queue"] == queue and _claimable(job, now)]
        if not claimable:
            return None
        job = min(claimable, key=lambda job: (job["available_at"], job["id"]))
        attempts = job["attempts"] + 1
        lease_until = now + settings.lease_ms
        store.append_locked(
            [{"type": "lease", "id": job["id"], "attempts": attempts, "lease_until": lease_until}])
        return {"id": job["id"], "payload": job["payload"], "attempts": attempts,
                "lease_until": lease_until, "token": str(attempts)}


def _holds(job, token, now) -> bool:
    return (job is not None and job["state"] == "leased"
            and token == str(job["attempts"]) and now < job.get("lease_until", 0))


def ack(job_id: str, token: str) -> bool:
    now = now_ms()
    with store._lock():
        job = store.load_state().get(job_id)
        if not _holds(job, token, now):
            return False
        store.append_locked([{"type": "ack", "id": job_id}])
        return True


def fail(job_id: str, token: str):
    now = now_ms()
    with store._lock():
        job = store.load_state().get(job_id)
        if not _holds(job, token, now):
            return False, None
        if job["attempts"] >= settings.max_attempts:
            new_state, available = "dead", now
        else:
            delay = settings.retry_backoff_ms * (2 ** (job["attempts"] - 1))
            new_state, available = "ready", now + delay
        store.append_locked(
            [{"type": "fail", "id": job_id, "state": new_state, "available_at": available}])
        return True, new_state


# --- command line ------------------------------------------------------------------------


def _cmd_enqueue(_args) -> int:
    requests = []
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            print("invalid request", file=sys.stderr)
            return 2
        if not isinstance(request, dict) or "queue" not in request or "payload" not in request:
            print("invalid request", file=sys.stderr)
            return 2
        requests.append(request)
    results = enqueue(requests)
    print(json.dumps({
        "enqueued": sum(1 for _, dup in results if not dup),
        "ids": [job_id for job_id, _ in results],
        "deduplicated": sum(1 for _, dup in results if dup),
    }))
    return 0


def _cmd_claim(args) -> int:
    result = claim(args.queue, args.worker)
    print(json.dumps(result if result is not None else {"id": None}))
    return 0


def _cmd_ack(args) -> int:
    print(json.dumps({"ok": ack(args.id, args.token)}))
    return 0


def _cmd_fail(args) -> int:
    ok, new_state = fail(args.id, args.token)
    print(json.dumps({"ok": ok, "state": new_state} if ok else {"ok": False}))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="taskq.queue")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("enqueue")
    claim_parser = sub.add_parser("claim")
    claim_parser.add_argument("--queue", required=True)
    claim_parser.add_argument("--worker")
    ack_parser = sub.add_parser("ack")
    ack_parser.add_argument("--id", required=True)
    ack_parser.add_argument("--token", required=True)
    fail_parser = sub.add_parser("fail")
    fail_parser.add_argument("--id", required=True)
    fail_parser.add_argument("--token", required=True)
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        return 2
    return {"enqueue": _cmd_enqueue, "claim": _cmd_claim,
            "ack": _cmd_ack, "fail": _cmd_fail}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
SOLUTION_EOF
