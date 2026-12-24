#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone log: partitions that agree, locked appends, recovery, and the missing commands.
set -e

cat > /app/ledger/log.py <<'SOLUTION_EOF'
"""The append-only log on disk, and its command line. See docs/LOG.md."""

import argparse
import fcntl
import json
import os
import struct
import sys
import time
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from ledger.config import settings

HEADER = struct.Struct(">II")          # length of the body, CRC-32 of the body
BODY = struct.Struct(">QQH")           # offset, timestamp in ms, length of the key
MAX_KEY = 65535


class Damaged(Exception):
    """A segment holds something that is not explained by an interrupted append."""

    def __init__(self, path: Path, position: int):
        super().__init__(f"{path}: damaged at byte {position}")
        self.path = path
        self.position = position


@dataclass(frozen=True)
class Record:
    offset: int
    timestamp: int
    key: bytes
    value: bytes


def encode(record: Record) -> bytes:
    body = BODY.pack(record.offset, record.timestamp, len(record.key)) + record.key + record.value
    return HEADER.pack(len(body), zlib.crc32(body)) + body


@dataclass
class Segment:
    """The content of a segment file."""

    path: Path
    records: list[Record]
    size: int                          # bytes of the complete records
    damaged: bool                      # whether something wrong follows them


def decode_segment(path: Path, newest: bool) -> Segment:
    """Read a segment up to the first record that is not complete and correct."""
    data = path.read_bytes()
    records = []
    position = 0
    expected = int(path.stem)
    while position < len(data):
        end = len(data) + 1
        if position + HEADER.size <= len(data):
            length, crc = HEADER.unpack_from(data, position)
            end = position + HEADER.size + length
        body = data[position + HEADER.size:end]
        if end > len(data) or length < BODY.size or zlib.crc32(body) != crc:
            # An interrupted append: the last thing in the newest segment.
            return Segment(path, records, position, not newest or end < len(data))
        offset, timestamp, key_length = BODY.unpack_from(body)
        key_end = BODY.size + key_length
        if offset != expected or key_end > len(body):
            return Segment(path, records, position, True)
        records.append(Record(offset, timestamp, body[BODY.size:key_end], body[key_end:]))
        expected += 1
        position = end
    return Segment(path, records, position, False)


def sync_folder(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Log:
    def __init__(self, root: Path | None = None):
        self.root = root or settings.data_dir / "log"
        self._tails = {}               # (topic, partition) -> (path, size, end offset)

    def _folder(self, topic: str, partition: int) -> Path:
        return self.root / topic / str(partition)

    def _segments(self, topic: str, partition: int) -> list[Path]:
        return sorted(self._folder(topic, partition).glob("*.seg"))

    @contextmanager
    def _locked(self, path: Path):
        with open(path, "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def topics(self) -> list[str]:
        return sorted(path.parent.name for path in self.root.glob("*/topic.json"))

    def partitions(self, topic: str) -> int:
        """Number of partitions; 0 if the topic does not exist."""
        try:
            return json.loads((self.root / topic / "topic.json").read_text())["partitions"]
        except FileNotFoundError:
            return 0

    def create(self, topic: str) -> int:
        count = self.partitions(topic)
        if count:
            return count
        folder = self.root / topic
        folder.mkdir(parents=True, exist_ok=True)
        with self._locked(folder / ".lock"):
            count = self.partitions(topic)
            if count == 0:
                count = settings.partitions
                for partition in range(count):
                    self._folder(topic, partition).mkdir(exist_ok=True)
                temporary = folder / ".topic.json"
                with open(temporary, "w") as f:
                    json.dump({"partitions": count}, f)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(temporary, folder / "topic.json")
                sync_folder(folder)
        return count

    def _read_segment(self, path: Path, newest: bool) -> Segment:
        segment = decode_segment(path, newest)
        if segment.damaged and newest:
            # Maybe a writer was just replacing an incomplete record.
            time.sleep(0.05)
            segment = decode_segment(path, newest)
        return segment

    def _tail(self, topic: str, partition: int, segments: list[Path]) -> tuple[Path, int, int]:
        """Path, size and end offset of the newest segment. Call it with the lock."""
        path = segments[-1]
        known = self._tails.get((topic, partition))
        if known and known[:2] == (path, path.stat().st_size):
            return known
        segment = decode_segment(path, newest=True)
        if segment.damaged:
            raise Damaged(path, segment.size)
        if segment.size < path.stat().st_size:
            os.truncate(path, segment.size)
        return path, segment.size, int(path.stem) + len(segment.records)

    def append(self, topic: str, key: str, value: bytes, timestamp: int | None = None):
        """Append one record and return (partition, offset)."""
        name = key.encode()
        partition = zlib.crc32(name) % self.create(topic)
        folder = self._folder(topic, partition)
        folder.mkdir(exist_ok=True)
        with self._locked(folder / ".lock"):
            segments = self._segments(topic, partition)
            path, size, offset = None, 0, 0
            if segments:
                path, size, offset = self._tail(topic, partition, segments)
            now = int(time.time() * 1000) if timestamp is None else timestamp
            data = encode(Record(offset, now, name, value))
            new = path is None or (size > 0 and size + len(data) > settings.segment_bytes)
            if new:
                path, size = folder / f"{offset:020d}.seg", 0
            with open(path, "ab", buffering=0) as f:
                f.write(data)
                os.fsync(f.fileno())
            if new:
                sync_folder(folder)
            self._tails[topic, partition] = (path, size + len(data), offset + 1)
        return partition, offset

    def start_offset(self, topic: str, partition: int) -> int:
        segments = self._segments(topic, partition)
        return int(segments[0].stem) if segments else 0

    def end_offset(self, topic: str, partition: int) -> int:
        """The offset the next record will get."""
        segments = self._segments(topic, partition)
        if not segments:
            return 0
        return int(segments[-1].stem) + len(self._read_segment(segments[-1], True).records)

    def scan(self, topic: str, partition: int, offset: int, limit: int):
        """Up to `limit` records from `offset` on, and the damage that ended the reading or None."""
        while True:
            segments = self._segments(topic, partition)
            records = []
            try:
                for index, path in enumerate(segments):
                    newest = index + 1 == len(segments)
                    if not newest and int(segments[index + 1].stem) <= offset:
                        continue
                    segment = self._read_segment(path, newest)
                    records += [r for r in segment.records if r.offset >= offset]
                    if len(records) >= limit:
                        break
                    if segment.damaged:
                        return records, Damaged(path, segment.size)
            except FileNotFoundError:  # deleted by retain in the meantime
                continue
            return records[:limit], None

    def read(self, topic: str, partition: int, offset: int, limit: int) -> list[Record]:
        """Up to `limit` records from `offset` on."""
        records, damage = self.scan(topic, partition, offset, limit)
        if damage and not records:
            raise damage
        return records

    def info(self, topic: str) -> list[dict]:
        result = []
        for partition in range(self.partitions(topic)):
            paths = self._segments(topic, partition)
            segments = [self._read_segment(path, path == paths[-1]) for path in paths]
            for segment in segments:
                if segment.damaged:
                    raise Damaged(segment.path, segment.size)
            result.append({
                "partition": partition,
                "start": int(paths[0].stem) if paths else 0,
                "end": int(paths[-1].stem) + len(segments[-1].records) if paths else 0,
                "segments": len(paths),
                "bytes": sum(segment.size for segment in segments),
            })
        return result

    def verify(self, topic: str) -> dict:
        errors = []
        count = 0
        for partition in range(self.partitions(topic)):
            paths = self._segments(topic, partition)
            for path in paths:
                segment = self._read_segment(path, path == paths[-1])
                count += len(segment.records)
                if segment.damaged:
                    errors.append({
                        "partition": partition, "segment": path.name, "position": segment.size,
                    })
        return {"ok": False, "errors": errors} if errors else {"ok": True, "records": count}

    def retain(self, topic: str, before: int) -> int:
        deleted = 0
        for partition in range(self.partitions(topic)):
            with self._locked(self._folder(topic, partition) / ".lock"):
                for path in self._segments(topic, partition)[:-1]:
                    segment = decode_segment(path, newest=False)
                    if segment.damaged:
                        raise Damaged(path, segment.size)
                    if any(record.timestamp >= before for record in segment.records):
                        break
                    path.unlink()
                    deleted += 1
        return deleted


def show(record: Record) -> dict:
    return {
        "offset": record.offset,
        "timestamp": record.timestamp,
        "key": record.key.decode(errors="replace"),
        "value": record.value.decode(errors="replace"),
    }


def parse_line(line: str) -> tuple[str, bytes, int | None]:
    """Raise ValueError unless the line is a valid record."""
    item = json.loads(line)
    if not isinstance(item, dict):
        raise ValueError("not an object")
    key, value, timestamp = item.get("key"), item.get("value"), item.get("timestamp")
    if not isinstance(key, str) or not isinstance(value, str):
        raise ValueError("key and value must be strings")
    if len(key.encode()) > MAX_KEY:
        raise ValueError("the key is too long")
    if timestamp is not None and (type(timestamp) is not int or not 0 <= timestamp < 2**64):
        raise ValueError("the timestamp must be a whole number")
    return key, value.encode(), timestamp


def append_lines(log: Log, topic: str) -> int:
    count = 0
    for number, line in enumerate(sys.stdin, 1):
        try:
            key, value, timestamp = parse_line(line)
        except ValueError as error:
            print(f"line {number}: {error}", file=sys.stderr)
            return 2
        log.append(topic, key, value, timestamp)
        count += 1
    print(json.dumps({"appended": count}))
    return 0


def run(log: Log, args) -> int:
    if args.command == "append":
        return append_lines(log, args.topic)
    if log.partitions(args.topic) == 0:
        print(f"no such topic: {args.topic}", file=sys.stderr)
        return 4
    if args.command == "read":
        if not 0 <= args.partition < log.partitions(args.topic):
            print(f"no such partition: {args.partition}", file=sys.stderr)
            return 4
        records, damage = log.scan(args.topic, args.partition, args.start, args.limit)
        for record in records:
            print(json.dumps(show(record)))
        if damage:
            raise damage
    elif args.command == "info":
        print(json.dumps(log.info(args.topic)))
    elif args.command == "verify":
        result = log.verify(args.topic)
        print(json.dumps(result))
        return 0 if result["ok"] else 5
    else:
        print(json.dumps({"deleted": log.retain(args.topic, args.before)}))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="ledger.log")
    commands = parser.add_subparsers(dest="command", required=True)
    added = {}
    for name in ("append", "read", "info", "verify", "retain"):
        added[name] = commands.add_parser(name)
        added[name].add_argument("topic")
    added["read"].add_argument("--partition", type=int, required=True)
    added["read"].add_argument("--from", dest="start", type=int, default=0)
    added["read"].add_argument("--limit", type=int, default=100)
    added["retain"].add_argument("--before", type=int, required=True)
    try:
        return run(Log(), parser.parse_args())
    except Damaged as error:
        print(error, file=sys.stderr)
        return 5


if __name__ == "__main__":
    sys.exit(main())
SOLUTION_EOF
