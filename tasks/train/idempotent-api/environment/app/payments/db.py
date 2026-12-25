"""The SQLite database that all server processes share, in the file DATABASE."""

import os
import sqlite3
import time
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS payments (
    id          TEXT PRIMARY KEY,
    merchant    TEXT NOT NULL,
    amount      INTEGER NOT NULL,
    currency    TEXT NOT NULL,
    description TEXT NOT NULL,
    status      TEXT NOT NULL,
    created_at  INTEGER NOT NULL,
    version     INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS payments_newest ON payments (merchant, created_at DESC, id DESC);
"""


def connect() -> sqlite3.Connection:
    """A connection in autocommit mode: every statement is a transaction of its own, unless it is in `transaction()`."""
    db = sqlite3.connect(os.environ.get("DATABASE", "payments.db"), timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    return db


@contextmanager
def reading():
    db = connect()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def transaction():
    """All statements in the block or none. Only one transaction runs at a time, in all processes together."""
    db = connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        try:
            yield db
        except BaseException:
            db.execute("ROLLBACK")
            raise
        db.execute("COMMIT")
    finally:
        db.close()


def create_tables(schema: str = SCHEMA) -> None:
    """Runs CREATE statements. Several processes can start at the same moment."""
    deadline = time.monotonic() + 10
    while True:
        try:
            with reading() as db:
                db.execute("PRAGMA journal_mode = WAL")
                db.executescript(schema)
            return
        except sqlite3.OperationalError:            # "database is locked": changing the mode does not wait
            if time.monotonic() > deadline:
                raise
            time.sleep(0.05)


def insert_payment(db: sqlite3.Connection, payment: dict) -> None:
    columns = ("id", "merchant", "amount", "currency", "description", "status", "created_at")
    db.execute(f"INSERT INTO payments ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
               [payment[column] for column in columns])


def find_payment(db: sqlite3.Connection, merchant: str, payment_id: str) -> sqlite3.Row | None:
    return db.execute("SELECT * FROM payments WHERE id = ? AND merchant = ?", (payment_id, merchant)).fetchone()


def public(payment) -> dict:
    """What the API shows of a payment (a row or a dictionary)."""
    return {key: payment[key] for key in ("id", "amount", "currency", "description", "status", "created_at")}
