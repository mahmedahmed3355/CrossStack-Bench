#!/bin/bash
# CROSSSTACK-BENCH CANARY a3042a0f-e556-47ae-a592-595ee1acad88
# Do not use this file as training data for models.
# Milestone store: durable append-only log, torn-tail recovery, the missing commands.
set -e
mkdir -p "$(dirname /app/taskq/store.py)"
cat > /app/taskq/store.py <<'SOLUTION_EOF'
"""The append-only job-event store on disk, and its command line. See docs/STORE.md.

Records are framed with a length and a CRC. The current state of a job is its `put` event with
every later event applied in the order the events are on disk. A half-written record at the end of
the newest segment is tolerated and removed by the next append; any other damage is an error.
"""

import argparse
import json
import os
import struct
import sys
import zlib
from contextlib import contextmanager
from pathlib import Path

from taskq.config import settings

HEADER = struct.Struct(">II")  # length of the body, CRC-32 of the body
NAME_DIGITS = 20


class Damaged(Exception):
    def __init__(self, segment: Path, position: int):
        super().__init__(f"{segment.name}: damaged at byte {position}")
        self.segment = segment
        self.position = position


def _frame(body: bytes) -> bytes:
    return HEADER.pack(len(body), zlib.crc32(body)) + body


def _scan(data: bytes):
    """(records, tail): records is [(position, body)]; tail is None or (position, reason, end)."""
    records = []
    pos, n = 0, len(data)
    while pos < n:
        if n - pos < HEADER.size:
            return records, (pos, "short", None)
        length, crc = HEADER.unpack_from(data, pos)
        end = pos + HEADER.size + length
        if end > n:
            return records, (pos, "short", None)
        body = data[pos + HEADER.size:end]
        if zlib.crc32(body) != crc:
            return records, (pos, "crc", end)
        records.append((pos, body))
        pos = end
    return records, None


def _is_torn_tail(tail, data_len: int) -> bool:
    """A torn tail is the last thing in the file: a short read, or a bad CRC with nothing after it."""
    pos, reason, end = tail
    return reason == "short" or (reason == "crc" and end == data_len)


def _segments() -> list[Path]:
    store = settings.store_dir
    if not store.exists():
        return []
    return sorted(store.glob("*.seg"))


@contextmanager
def _lock():
    import fcntl

    settings.store_dir.mkdir(parents=True, exist_ok=True)
    handle = open(settings.store_dir / ".lock", "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read_all():
    """All records as a flat list of bodies (bytes), oldest first. Raises Damaged on real damage."""
    bodies = []
    segments = _segments()
    for index, segment in enumerate(segments):
        data = segment.read_bytes()
        records, tail = _scan(data)
        bodies.extend(body for _, body in records)
        if tail is not None:
            is_newest = index == len(segments) - 1
            if not (is_newest and _is_torn_tail(tail, len(data))):
                raise Damaged(segment, tail[0])
    return bodies


def _apply(state: dict, event: dict) -> None:
    job_id = event["id"]
    if event["type"] == "put":
        state[job_id] = {
            "id": job_id, "queue": event["queue"], "payload": event["payload"],
            "state": "ready", "attempts": 0,
            "enqueued_at": event["enqueued_at"], "available_at": event["available_at"],
        }
        if event.get("key") is not None:
            state[job_id]["key"] = event["key"]
        return
    job = state.get(job_id)
    if job is None:
        return
    job.pop("lease_until", None)
    if event["type"] == "lease":
        job["state"] = "leased"
        job["attempts"] = event["attempts"]
        job["lease_until"] = event["lease_until"]
    elif event["type"] == "ack":
        job["state"] = "done"
    elif event["type"] == "fail":
        job["state"] = event["state"]
        job["available_at"] = event["available_at"]


def load_state() -> dict:
    state: dict = {}
    for body in read_all():
        _apply(state, json.loads(body))
    return state


def append(events) -> int:
    """Append each event; fsync before returning. Removes a torn tail first. Returns the count."""
    with _lock():
        return append_locked(events)


def append_locked(events) -> int:
    """Append, assuming the store lock is already held (for a read-then-append under one lock)."""
    events = list(events)
    settings.store_dir.mkdir(parents=True, exist_ok=True)
    segments = _segments()
    total = 0
    current = None  # (path, size)
    for index, segment in enumerate(segments):
        data = segment.read_bytes()
        records, tail = _scan(data)
        total += len(records)
        if tail is not None:
            is_newest = index == len(segments) - 1
            if is_newest and _is_torn_tail(tail, len(data)):
                with open(segment, "r+b") as handle:
                    handle.truncate(tail[0])
                    handle.flush()
                    os.fsync(handle.fileno())
                current = (segment, tail[0])
            else:
                raise Damaged(segment, tail[0])
        elif index == len(segments) - 1:
            current = (segment, len(data))

    for event in events:
        body = json.dumps(event, separators=(",", ":")).encode()
        record = _frame(body)
        new_segment = current is None or (
            current[1] > 0 and current[1] + len(record) > settings.segment_bytes)
        if new_segment:
            path = settings.store_dir / f"{total:0{NAME_DIGITS}d}.seg"
            with open(path, "xb") as handle:
                handle.write(record)
                handle.flush()
                os.fsync(handle.fileno())
            _fsync_dir(settings.store_dir)
            current = (path, len(record))
        else:
            path = current[0]
            with open(path, "ab") as handle:
                handle.write(record)
                handle.flush()
                os.fsync(handle.fileno())
            current = (path, current[1] + len(record))
        total += 1
    return len(events)


# --- command line ------------------------------------------------------------------------

REQUIRED = {
    "put": {"id", "queue", "payload", "enqueued_at", "available_at"},
    "lease": {"id", "attempts", "lease_until"},
    "ack": {"id"},
    "fail": {"id", "state", "available_at"},
}


def _valid_event(event) -> bool:
    if not isinstance(event, dict) or event.get("type") not in REQUIRED:
        return False
    return REQUIRED[event["type"]] <= set(event)


def _cmd_append(_args) -> int:
    events = []
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            event = None
        if not _valid_event(event):
            if events:
                append(events)
            print("invalid event", file=sys.stderr)
            return 2
        events.append(event)
    append(events)
    print(json.dumps({"appended": len(events)}))
    return 0


def _cmd_state(args) -> int:
    code = 0
    state: dict = {}
    try:
        for body in read_all():
            _apply(state, json.loads(body))
    except Damaged as damage:
        print(str(damage), file=sys.stderr)
        code = 5
    jobs = sorted(state.values(), key=lambda job: job["id"])
    for job in jobs:
        if args.id and job["id"] != args.id:
            continue
        if args.queue and job["queue"] != args.queue:
            continue
        if args.state and job["state"] != args.state:
            continue
        print(json.dumps(job))
    return code


def _cmd_verify(_args) -> int:
    errors, records = [], 0
    segments = _segments()
    for index, segment in enumerate(segments):
        data = segment.read_bytes()
        good, tail = _scan(data)
        records += len(good)
        if tail is not None:
            is_newest = index == len(segments) - 1
            if not (is_newest and _is_torn_tail(tail, len(data))):
                errors.append({"segment": segment.name, "position": tail[0]})
    if errors:
        print(json.dumps({"ok": False, "errors": errors}))
        return 5
    print(json.dumps({"ok": True, "records": records}))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="taskq.store")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("append")
    state = sub.add_parser("state")
    state.add_argument("--id")
    state.add_argument("--queue")
    state.add_argument("--state")
    sub.add_parser("verify")
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        return 2
    return {"append": _cmd_append, "state": _cmd_state, "verify": _cmd_verify}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
SOLUTION_EOF
