#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone windows: all state in the database, a clock per partition, results published once.
set -e

cat > /app/ledger/windows.py <<'SOLUTION_EOF'
"""Totals per merchant and minute, by the time of the events. See docs/WINDOWS.md.

All state is in the database and changes together with the offsets. Only the records in the results
topic are outside of its transactions, so before publishing we look for results that are already there.
"""

import argparse
import json
import re
import signal
import sqlite3
import sys
import time

from ledger.config import settings
from ledger.log import Log
from ledger.money import DECIMALS

SOURCE = "payment-events"
RESULTS = "window-results"
BATCH = 500
AMOUNT = re.compile(r"(-?)([0-9]+)(?:\.([0-9]+))?")

SCHEMA = """
CREATE TABLE IF NOT EXISTS windows (
    merchant TEXT, currency TEXT, start INTEGER, count INTEGER, total_minor INTEGER,
    final INTEGER, PRIMARY KEY (merchant, currency, start)
);
CREATE INDEX IF NOT EXISTS windows_open ON windows (start) WHERE final = 0;
CREATE TABLE IF NOT EXISTS late (
    id TEXT, merchant TEXT, currency TEXT, amount_minor INTEGER, time INTEGER
);
CREATE TABLE IF NOT EXISTS rejected (partition INTEGER, "offset" INTEGER, reason TEXT);
CREATE TABLE IF NOT EXISTS offsets (partition INTEGER PRIMARY KEY, next_offset INTEGER);
CREATE TABLE IF NOT EXISTS clocks (partition INTEGER PRIMARY KEY, time INTEGER);
CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS result_offsets (partition INTEGER PRIMARY KEY, next_offset INTEGER);
CREATE TABLE IF NOT EXISTS published (
    merchant TEXT, currency TEXT, start INTEGER, PRIMARY KEY (merchant, currency, start)
);
"""


class Invalid(Exception):
    pass


def to_minor(amount, currency) -> int:
    if not isinstance(currency, str) or currency not in DECIMALS:
        raise Invalid(f"invalid currency: {currency!r}")
    match = AMOUNT.fullmatch(amount) if isinstance(amount, str) else None
    if not match or len(match[3] or "") > DECIMALS[currency]:
        raise Invalid(f"invalid amount: {amount!r} {currency}")
    minor = int(match[1] + match[2] + (match[3] or "").ljust(DECIMALS[currency], "0"))
    if abs(minor) >= 2**53:
        raise Invalid("the amount is too large")
    return minor


def to_text(minor: int, currency: str) -> str:
    decimals = DECIMALS[currency]
    digits = str(abs(minor)).rjust(decimals + 1, "0")
    text = f"{digits[:-decimals]}.{digits[-decimals:]}" if decimals else digits
    return f"-{text}" if minor < 0 else text


def parse(value: bytes) -> tuple[str, str, str, int, int]:
    try:
        event = json.loads(value)
    except ValueError:
        raise Invalid("not JSON") from None
    if not isinstance(event, dict):
        raise Invalid("not an object")
    for name in ("id", "merchant"):
        if not isinstance(event.get(name), str) or not event[name]:
            raise Invalid(f"invalid {name}")
    if type(event.get("time")) is not int or abs(event["time"]) >= 2**53:
        raise Invalid("invalid time")
    minor = to_minor(event.get("amount"), event.get("currency"))
    return event["id"], event["merchant"], event["currency"], minor, event["time"]


class Aggregator:
    def __init__(self, db: sqlite3.Connection, log: Log):
        self.db = db
        self.log = log
        self.size = settings.window_seconds * 1000
        self.lateness = settings.allowed_lateness_seconds * 1000

    def add(self, clock: int | None, event: tuple) -> int | None:
        """Take one event and return the new clock of its partition."""
        id_, merchant, currency, minor, moment = event
        if self.db.execute("INSERT OR IGNORE INTO seen VALUES (?)", (id_,)).rowcount == 0:
            return clock
        start = moment // self.size * self.size
        if clock is not None and start + self.size + self.lateness <= clock:
            self.db.execute("INSERT INTO late VALUES (?, ?, ?, ?, ?)", event)
        else:
            self.db.execute(
                "INSERT INTO windows VALUES (?, ?, ?, 1, ?, 0) ON CONFLICT DO UPDATE "
                "SET count = count + 1, total_minor = total_minor + excluded.total_minor",
                (merchant, currency, start, minor),
            )
        return moment if clock is None else max(clock, moment)

    def value(self, sql: str, *args):
        row = self.db.execute(sql, args).fetchone()
        return row[0] if row else None

    def read_partition(self, partition: int) -> int:
        offset = self.value("SELECT next_offset FROM offsets WHERE partition = ?", partition)
        clock = self.value("SELECT time FROM clocks WHERE partition = ?", partition)
        records = self.log.read(SOURCE, partition, offset or 0, BATCH)
        for record in records:
            try:
                clock = self.add(clock, parse(record.value))
            except Invalid as error:
                self.db.execute(
                    "INSERT INTO rejected VALUES (?, ?, ?)", (partition, record.offset, str(error))
                )
        if records:
            self.db.execute(
                "INSERT OR REPLACE INTO offsets VALUES (?, ?)", (partition, records[-1].offset + 1)
            )
        if clock is not None:
            self.db.execute("INSERT OR REPLACE INTO clocks VALUES (?, ?)", (partition, clock))
        return len(records)

    def find_published(self) -> None:
        """Remember the results in the log that this database does not know yet."""
        for partition in range(self.log.partitions(RESULTS)):
            offset = self.value(
                "SELECT next_offset FROM result_offsets WHERE partition = ?", partition
            ) or 0
            while records := self.log.read(RESULTS, partition, offset, BATCH):
                for record in records:
                    result = json.loads(record.value)
                    self.db.execute(
                        "INSERT OR IGNORE INTO published VALUES (?, ?, ?)",
                        (result["merchant"], result["currency"], result["start"]),
                    )
                offset = records[-1].offset + 1
            self.db.execute("INSERT OR REPLACE INTO result_offsets VALUES (?, ?)", (partition, offset))

    def finish_windows(self, partitions: int) -> None:
        count, clock = self.db.execute("SELECT count(*), min(time) FROM clocks").fetchone()
        if count < partitions:
            return
        closed = self.db.execute(
            "SELECT merchant, currency, start, count, total_minor FROM windows "
            "WHERE final = 0 AND start <= ? ORDER BY start, merchant, currency",
            (clock - self.size - self.lateness,),
        ).fetchall()
        if not closed:
            return
        self.find_published()
        for merchant, currency, start, events, total in closed:
            if self.value(
                "SELECT 1 FROM published WHERE merchant = ? AND currency = ? AND start = ?",
                merchant, currency, start,
            ) is None:
                end = start + self.size
                result = {
                    "merchant": merchant, "currency": currency, "start": start, "end": end,
                    "count": events, "total": to_text(total, currency),
                }
                self.log.append(RESULTS, merchant, json.dumps(result).encode(), max(end, 0))
            self.db.execute(
                "UPDATE windows SET final = 1 WHERE merchant = ? AND currency = ? AND start = ?",
                (merchant, currency, start),
            )

    def step(self) -> int:
        """Process the next batch of every partition, in one transaction."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            partitions = self.log.partitions(SOURCE)
            total = sum(self.read_partition(partition) for partition in range(partitions))
            if total:
                self.finish_windows(partitions)
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return total


def use_wal(db: sqlite3.Connection) -> None:
    """Switch to WAL. SQLite does not wait here when another process does the same."""
    deadline = time.monotonic() + 30
    while True:
        try:
            db.execute("PRAGMA journal_mode = WAL")
            return
        except sqlite3.OperationalError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.05)


def main() -> int:
    parser = argparse.ArgumentParser(prog="ledger.windows")
    parser.add_argument("--once", action="store_true", help="stop at the end of the log")
    args = parser.parse_args()

    stopping = []
    signal.signal(signal.SIGTERM, lambda *_: stopping.append(True))
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(settings.windows_db, timeout=30, isolation_level=None)
    use_wal(db)
    db.executescript("BEGIN IMMEDIATE;" + SCHEMA + "COMMIT;")
    aggregator = Aggregator(db, Log())
    while not stopping:
        if aggregator.step() == 0:
            if args.once:
                break
            time.sleep(0.2)
    db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
SOLUTION_EOF
