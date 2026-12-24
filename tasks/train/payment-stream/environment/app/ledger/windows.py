"""Totals per merchant and minute, by the time of the events. See docs/WINDOWS.md."""

import argparse
import json
import sqlite3
import sys
import time
from collections import defaultdict

from ledger.config import settings
from ledger.log import Log

SOURCE = "payment-events"
RESULTS = "window-results"
BATCH = 500

SCHEMA = """
CREATE TABLE IF NOT EXISTS windows (
    merchant TEXT, currency TEXT, start INTEGER, count INTEGER, total_minor INTEGER,
    final INTEGER, PRIMARY KEY (merchant, currency, start)
);
CREATE TABLE IF NOT EXISTS late (
    id TEXT, merchant TEXT, currency TEXT, amount_minor INTEGER, time INTEGER
);
CREATE TABLE IF NOT EXISTS rejected (partition INTEGER, "offset" INTEGER, reason TEXT);
CREATE TABLE IF NOT EXISTS offsets (partition INTEGER PRIMARY KEY, next_offset INTEGER);
"""


class Aggregator:
    def __init__(self, db: sqlite3.Connection, log: Log):
        self.db = db
        self.log = log
        self.size = settings.window_seconds * 1000
        self.lateness = settings.allowed_lateness_seconds * 1000
        self.windows = defaultdict(lambda: [0, 0])
        self.watermark = 0

    def add(self, event: dict) -> None:
        start = round(event["time"] / self.size) * self.size
        amount = int(float(event["amount"]) * 100)
        if start + self.size + self.lateness <= self.watermark:
            self.db.execute(
                "INSERT INTO late VALUES (?, ?, ?, ?, ?)",
                (event["id"], event["merchant"], event["currency"], amount, event["time"]),
            )
            return
        window = self.windows[event["merchant"], event["currency"], start]
        window[0] += 1
        window[1] += amount
        self.watermark = max(self.watermark, event["time"])

    def write(self) -> None:
        for (merchant, currency, start), (count, total) in self.windows.items():
            end = start + self.size
            final = end + self.lateness <= self.watermark
            self.db.execute(
                "INSERT OR REPLACE INTO windows VALUES (?, ?, ?, ?, ?, ?)",
                (merchant, currency, start, count, total, final),
            )
            if final:
                value = {
                    "merchant": merchant,
                    "currency": currency,
                    "start": start,
                    "end": end,
                    "count": count,
                    "total": f"{total / 100:.2f}",
                }
                self.log.append(RESULTS, merchant, json.dumps(value).encode(), end)

    def step(self) -> int:
        """Process the next batch of every partition. Returns the number of events read."""
        total = 0
        for partition in range(self.log.partitions(SOURCE)):
            row = self.db.execute(
                "SELECT next_offset FROM offsets WHERE partition = ?", (partition,)
            ).fetchone()
            records = self.log.read(SOURCE, partition, row[0] if row else 0, BATCH)
            for record in records:
                self.add(json.loads(record.value))
            if records:
                self.db.execute(
                    "INSERT OR REPLACE INTO offsets VALUES (?, ?)",
                    (partition, records[-1].offset + 1),
                )
            total += len(records)
        if total:
            self.write()
            self.db.commit()
        return total


def main() -> int:
    parser = argparse.ArgumentParser(prog="ledger.windows")
    parser.add_argument("--once", action="store_true", help="stop at the end of the log")
    args = parser.parse_args()

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(settings.windows_db, timeout=30)
    db.executescript("PRAGMA journal_mode = WAL;" + SCHEMA)
    aggregator = Aggregator(db, Log())
    while True:
        if aggregator.step() == 0:
            if args.once:
                return 0
            time.sleep(0.2)


if __name__ == "__main__":
    sys.exit(main())
