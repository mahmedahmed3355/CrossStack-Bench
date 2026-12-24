"""The append-only log on disk, and its command line. See docs/LOG.md."""

import argparse
import json
import struct
import sys
import time
import zlib
from dataclasses import dataclass
from pathlib import Path

from ledger.config import settings

HEADER = struct.Struct(">II")          # length of the body, CRC-32 of the body
BODY = struct.Struct(">QQH")           # offset, timestamp in ms, length of the key


@dataclass(frozen=True)
class Record:
    offset: int
    timestamp: int
    key: bytes
    value: bytes


def encode(record: Record) -> bytes:
    body = BODY.pack(record.offset, record.timestamp, len(record.key)) + record.key + record.value
    return HEADER.pack(len(body), zlib.crc32(body)) + body


def decode_segment(path: Path) -> list[Record]:
    data = path.read_bytes()
    records = []
    position = 0
    while position < len(data):
        length, crc = HEADER.unpack_from(data, position)
        body = data[position + HEADER.size:position + HEADER.size + length]
        offset, timestamp, key_length = BODY.unpack_from(body)
        key_end = BODY.size + key_length
        records.append(Record(offset, timestamp, body[BODY.size:key_end], body[key_end:]))
        position += HEADER.size + length
    return records


class Log:
    def __init__(self, root: Path | None = None):
        self.root = root or settings.data_dir / "log"

    def _folder(self, topic: str, partition: int) -> Path:
        return self.root / topic / str(partition)

    def _segments(self, topic: str, partition: int) -> list[Path]:
        return sorted(self._folder(topic, partition).glob("*.seg"))

    def topics(self) -> list[str]:
        return sorted(path.parent.name for path in self.root.glob("*/topic.json"))

    def partitions(self, topic: str) -> int:
        """Number of partitions; 0 if the topic does not exist."""
        file = self.root / topic / "topic.json"
        return json.loads(file.read_text())["partitions"] if file.exists() else 0

    def create(self, topic: str) -> int:
        count = self.partitions(topic)
        if count == 0:
            count = settings.partitions
            for partition in range(count):
                self._folder(topic, partition).mkdir(parents=True, exist_ok=True)
            (self.root / topic / "topic.json").write_text(json.dumps({"partitions": count}))
        return count

    def append(self, topic: str, key: str, value: bytes, timestamp: int | None = None):
        """Append one record and return (partition, offset)."""
        partition = hash(key) % self.create(topic)
        offset = self.end_offset(topic, partition)
        now = int(time.time() * 1000) if timestamp is None else timestamp
        data = encode(Record(offset, now, key.encode(), value))
        segments = self._segments(topic, partition)
        if not segments or segments[-1].stat().st_size > settings.segment_bytes:
            path = self._folder(topic, partition) / f"{offset:020d}.seg"
        else:
            path = segments[-1]
        with open(path, "ab") as f:
            f.write(data)
        return partition, offset

    def start_offset(self, topic: str, partition: int) -> int:
        segments = self._segments(topic, partition)
        return int(segments[0].stem) if segments else 0

    def end_offset(self, topic: str, partition: int) -> int:
        """The offset the next record will get."""
        segments = self._segments(topic, partition)
        if not segments:
            return 0
        return int(segments[-1].stem) + len(decode_segment(segments[-1]))

    def read(self, topic: str, partition: int, offset: int, limit: int) -> list[Record]:
        """Up to `limit` records from `offset` on."""
        segments = self._segments(topic, partition)
        records = []
        for index, path in enumerate(segments):
            if index + 1 < len(segments) and int(segments[index + 1].stem) <= offset:
                continue
            records += [r for r in decode_segment(path) if r.offset >= offset]
            if len(records) >= limit:
                break
        return records[:limit]


def show(record: Record) -> dict:
    return {
        "offset": record.offset,
        "timestamp": record.timestamp,
        "key": record.key.decode(),
        "value": record.value.decode(errors="replace"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="ledger.log")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("append")
    command.add_argument("topic")
    command = commands.add_parser("read")
    command.add_argument("topic")
    command.add_argument("--partition", type=int, required=True)
    command.add_argument("--from", dest="start", type=int, default=0)
    command.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()

    log = Log()
    if args.command == "append":
        count = 0
        for line in sys.stdin:
            item = json.loads(line)
            log.append(args.topic, item["key"], item["value"].encode(), item.get("timestamp"))
            count += 1
        print(json.dumps({"appended": count}))
    else:
        for record in log.read(args.topic, args.partition, args.start, args.limit):
            print(json.dumps(show(record)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
