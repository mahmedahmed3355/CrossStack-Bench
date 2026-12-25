"""The replica's database. Do not change: the checks read it directly.

Always open the database with connect(): it is the only way in (the checks rely on it)."""

import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS rows (key TEXT PRIMARY KEY, data TEXT NOT NULL, lsn INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS tombstones (key TEXT PRIMARY KEY, lsn INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS stats (name TEXT PRIMARY KEY, value INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
STATS = ("inserted", "updated", "deleted", "skipped")


def connect(path: str) -> sqlite3.Connection:
    """A connection with the schema in place. Python's default transaction handling: a transaction starts
    with the first change and ends with commit() or rollback()."""
    conn = sqlite3.connect(path, timeout=30)
    conn.executescript(SCHEMA)
    conn.executemany("INSERT OR IGNORE INTO stats (name, value) VALUES (?, 0)", [(s,) for s in STATS])
    conn.commit()
    return conn


def get_row(conn, key: str):
    """(row dict, lsn) or None."""
    found = conn.execute("SELECT data, lsn FROM rows WHERE key = ?", (key,)).fetchone()
    return None if found is None else (json.loads(found[0]), found[1])


def put_row(conn, key: str, row: dict, lsn: int) -> None:
    conn.execute("INSERT INTO rows (key, data, lsn) VALUES (?, ?, ?) "
                 "ON CONFLICT (key) DO UPDATE SET data = excluded.data, lsn = excluded.lsn",
                 (key, json.dumps(row, sort_keys=True), lsn))


def remove_row(conn, key: str) -> None:
    conn.execute("DELETE FROM rows WHERE key = ?", (key,))


def add_stat(conn, name: str, amount: int) -> None:
    conn.execute("UPDATE stats SET value = value + ? WHERE name = ?", (amount, name))
