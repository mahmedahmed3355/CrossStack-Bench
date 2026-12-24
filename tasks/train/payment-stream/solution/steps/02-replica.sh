#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone replica: the result of all changes in the order of lsn, whatever order they come in.
set -e

cat > /app/ledger/replicate.py <<'SOLUTION_EOF'
"""Applies the change events of the source database to the replica. See docs/REPLICA.md.

Events come in any order, so the replica remembers which event every value is from: `versions` has
the newest change and the newest delete of a row, `columns` the newest value of each column since that
delete. The tables that others read are made from these two.
"""

import argparse
import json
import re
import signal
import sqlite3
import sys
import time
from datetime import UTC, datetime, timedelta

from ledger.config import settings
from ledger.log import Log
from ledger.money import DECIMALS

TOPIC = "changes"
BATCH = 500
UNCHANGED = "__unchanged__"
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
AMOUNT = re.compile(r"(-?)([0-9]+)(?:\.([0-9]+))?")
SOURCE_COLUMNS = {
    "accounts": ("name", "country", "status"),
    "payments": ("account_id", "merchant", "currency", "amount", "status", "created_at"),
}
CAN_BE_UNCHANGED = {("accounts", "name"), ("accounts", "country"), ("payments", "merchant")}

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
CREATE TABLE IF NOT EXISTS versions (
    tbl TEXT, id TEXT, changed INTEGER, deleted INTEGER, PRIMARY KEY (tbl, id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS columns (
    tbl TEXT, id TEXT, name TEXT, lsn INTEGER, value, PRIMARY KEY (tbl, id, name)
) WITHOUT ROWID;
"""


class Invalid(Exception):
    pass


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


def connect() -> sqlite3.Connection:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(settings.replica_db, timeout=30, isolation_level=None)
    use_wal(db)
    db.executescript("BEGIN IMMEDIATE;" + SCHEMA + "COMMIT;")
    return db


# --- events ------------------------------------------------------------------------------


def to_minor(amount: str, currency: str) -> int:
    match = AMOUNT.fullmatch(amount)
    if currency not in DECIMALS or not match:
        raise Invalid(f"invalid amount or currency: {amount!r} {currency!r}")
    sign, whole, fraction = match.groups(default="")
    if len(fraction) > DECIMALS[currency]:
        raise Invalid(f"too many decimals for {currency}: {amount!r}")
    minor = int(sign + whole + fraction.ljust(DECIMALS[currency], "0"))
    if abs(minor) >= 2**63:
        raise Invalid("the amount is too large")
    return minor


def to_milliseconds(text: str) -> int:
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise Invalid(f"invalid time: {text!r}") from None
    if moment.tzinfo is None:
        raise Invalid(f"a time without an offset: {text!r}")
    return (moment - EPOCH) // timedelta(milliseconds=1)


def is_id(value) -> bool:
    return isinstance(value, str) and value != ""


def parse(value: bytes) -> tuple[str, int, str | None, str | None, dict]:
    """Table, lsn, the id that goes away, the id that is written, and its columns."""
    try:
        event = json.loads(value)
    except ValueError:
        raise Invalid("not JSON") from None
    if not isinstance(event, dict):
        raise Invalid("not an object")
    table, op, lsn = event.get("table"), event.get("op"), event.get("lsn")
    before, after = event.get("before"), event.get("after")
    if not isinstance(table, str) or table not in SOURCE_COLUMNS:
        raise Invalid(f"unknown table: {table!r}")
    if op not in ("c", "u", "d"):
        raise Invalid(f"unknown op: {op!r}")
    if type(lsn) is not int or abs(lsn) >= 2**63:
        raise Invalid(f"invalid lsn: {lsn!r}")
    old_id = before.get("id") if isinstance(before, dict) else None
    if op == "d":
        if not is_id(old_id):
            raise Invalid("a delete without an id")
        return table, lsn, old_id, None, {}

    if not isinstance(after, dict) or not is_id(after.get("id")):
        raise Invalid("no id in after")
    columns = {}
    for name in SOURCE_COLUMNS[table]:
        if not isinstance(after.get(name), str):
            raise Invalid(f"missing or invalid column: {name}")
        if after[name] != UNCHANGED or (table, name) not in CAN_BE_UNCHANGED:
            columns[name] = after[name]
    if table == "payments":
        columns["amount_minor"] = to_minor(columns.pop("amount"), columns["currency"])
        columns["created_at"] = to_milliseconds(columns["created_at"])
    renamed = op == "u" and is_id(old_id) and old_id != after["id"]
    return table, lsn, old_id if renamed else None, after["id"], columns


# --- replica -----------------------------------------------------------------------------


def versions(db: sqlite3.Connection, table: str, id_: str) -> tuple[int | None, int | None]:
    row = db.execute(
        "SELECT changed, deleted FROM versions WHERE tbl = ? AND id = ?", (table, id_)
    ).fetchone()
    return row or (None, None)


def newest(a: int | None, b: int) -> int:
    return b if a is None else max(a, b)


def refresh(db: sqlite3.Connection, table: str, id_: str, changed, deleted) -> None:
    """Store the versions of a row and write the row that others see."""
    db.execute("INSERT OR REPLACE INTO versions VALUES (?, ?, ?, ?)", (table, id_, changed, deleted))
    if changed is None or (deleted is not None and deleted >= changed):
        db.execute(f"DELETE FROM {table} WHERE id = ?", (id_,))
        return
    row = {"id": id_} | dict(db.execute(
        "SELECT name, value FROM columns WHERE tbl = ? AND id = ?", (table, id_)
    ))
    marks = ", ".join("?" for _ in row)
    db.execute(
        f"INSERT OR REPLACE INTO {table} ({', '.join(row)}) VALUES ({marks})", tuple(row.values())
    )


def delete(db: sqlite3.Connection, table: str, id_: str, lsn: int) -> None:
    changed, deleted = versions(db, table, id_)
    db.execute("DELETE FROM columns WHERE tbl = ? AND id = ? AND lsn <= ?", (table, id_, lsn))
    refresh(db, table, id_, changed, newest(deleted, lsn))


def write(db: sqlite3.Connection, table: str, id_: str, lsn: int, columns: dict) -> None:
    changed, deleted = versions(db, table, id_)
    if deleted is not None and lsn <= deleted:
        return
    db.executemany(
        "INSERT INTO columns VALUES (?, ?, ?, ?, ?) ON CONFLICT DO UPDATE "
        "SET lsn = excluded.lsn, value = excluded.value WHERE excluded.lsn > lsn",
        [(table, id_, name, lsn, value) for name, value in columns.items()],
    )
    refresh(db, table, id_, newest(changed, lsn), deleted)


def apply(db: sqlite3.Connection, value: bytes) -> None:
    table, lsn, old_id, new_id, columns = parse(value)
    if old_id is not None:
        delete(db, table, old_id, lsn)
    if new_id is not None:
        write(db, table, new_id, lsn, columns)


def step_partition(db: sqlite3.Connection, log: Log, partition: int) -> int:
    """Apply the next batch, in one transaction together with the new offset."""
    db.execute("BEGIN IMMEDIATE")
    try:
        row = db.execute(
            "SELECT next_offset FROM offsets WHERE topic = ? AND partition = ?", (TOPIC, partition)
        ).fetchone()
        records = log.read(TOPIC, partition, row[0] if row else 0, BATCH)
        for record in records:
            try:
                apply(db, record.value)
            except Invalid as error:
                db.execute(
                    "INSERT INTO dead_letters VALUES (?, ?, ?, ?, ?)",
                    (TOPIC, partition, record.offset, str(error), record.value),
                )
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
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    return len(records)


def main() -> int:
    parser = argparse.ArgumentParser(prog="ledger.replicate")
    parser.add_argument("--once", action="store_true", help="stop at the end of the log")
    args = parser.parse_args()

    stopping = []
    signal.signal(signal.SIGTERM, lambda *_: stopping.append(True))
    db = connect()
    log = Log()
    while not stopping:
        total = 0
        for partition in range(log.partitions(TOPIC)):
            if not stopping:
                total += step_partition(db, log, partition)
        if total == 0:
            if args.once:
                break
            time.sleep(0.2)
    db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
SOLUTION_EOF
