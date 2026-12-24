"""Applies the change events of the source database to the replica. See docs/REPLICA.md."""

import argparse
import json
import sqlite3
import sys
import time
from datetime import datetime

from ledger.config import settings
from ledger.log import Log

TOPIC = "changes"
BATCH = 500

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY, name TEXT, country TEXT, status TEXT
);
CREATE TABLE IF NOT EXISTS payments (
    id TEXT PRIMARY KEY, account_id TEXT, merchant TEXT, currency TEXT,
    amount_minor INTEGER, status TEXT, created_at INTEGER
);
CREATE INDEX IF NOT EXISTS payments_time ON payments (created_at, id);
CREATE TABLE IF NOT EXISTS offsets (
    topic TEXT, partition INTEGER, next_offset INTEGER, PRIMARY KEY (topic, partition)
);
CREATE TABLE IF NOT EXISTS dead_letters (
    topic TEXT, partition INTEGER, "offset" INTEGER, reason TEXT, value BLOB
);
CREATE TABLE IF NOT EXISTS stats (name TEXT PRIMARY KEY, value INTEGER);
"""


def connect() -> sqlite3.Connection:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(settings.replica_db, timeout=30)
    db.executescript("PRAGMA journal_mode = WAL;" + SCHEMA)
    return db


def to_row(table: str, after: dict) -> dict:
    if table == "accounts":
        return {name: after[name] for name in ("id", "name", "country", "status")}
    created = datetime.fromisoformat(after["created_at"][:19])
    return {
        "id": after["id"],
        "account_id": after["account_id"],
        "merchant": after["merchant"],
        "currency": after["currency"],
        "amount_minor": int(float(after["amount"]) * 100),
        "status": after["status"],
        "created_at": int(created.timestamp() * 1000),
    }


def apply(db: sqlite3.Connection, event: dict) -> None:
    table = event["table"]
    if event["op"] == "d":
        db.execute(f"DELETE FROM {table} WHERE id = ?", (event["before"]["id"],))
        return
    row = to_row(table, event["after"])
    marks = ", ".join("?" for _ in row)
    db.execute(
        f"INSERT OR REPLACE INTO {table} ({', '.join(row)}) VALUES ({marks})", tuple(row.values())
    )


def next_offset(db: sqlite3.Connection, partition: int) -> int:
    row = db.execute(
        "SELECT next_offset FROM offsets WHERE topic = ? AND partition = ?", (TOPIC, partition)
    ).fetchone()
    return row[0] if row else 0


def step(db: sqlite3.Connection, log: Log) -> int:
    """Apply the next batch of every partition. Returns the number of events read."""
    total = 0
    for partition in range(log.partitions(TOPIC)):
        records = log.read(TOPIC, partition, next_offset(db, partition), BATCH)
        for record in records:
            apply(db, json.loads(record.value))
            db.commit()
        if records:
            db.execute(
                "INSERT OR REPLACE INTO offsets VALUES (?, ?, ?)",
                (TOPIC, partition, records[-1].offset + 1),
            )
            db.execute(
                "INSERT INTO stats VALUES ('events_read', ?) "
                "ON CONFLICT (name) DO UPDATE SET value = value + excluded.value",
                (len(records),),
            )
            db.commit()
        total += len(records)
    return total


def main() -> int:
    parser = argparse.ArgumentParser(prog="ledger.replicate")
    parser.add_argument("--once", action="store_true", help="stop at the end of the log")
    args = parser.parse_args()

    db = connect()
    log = Log()
    while True:
        if step(db, log) == 0:
            if args.once:
                return 0
            time.sleep(0.2)


if __name__ == "__main__":
    sys.exit(main())
