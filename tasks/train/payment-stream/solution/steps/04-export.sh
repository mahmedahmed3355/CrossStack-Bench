#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone export: days in local time, one snapshot, files that are safe to read.
set -e

cat > /app/ledger/export.py <<'SOLUTION_EOF'
"""Daily exports of the replica. See docs/EXPORT.md."""

import argparse
import gzip
import hashlib
import json
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from ledger.config import settings
from ledger.money import DECIMALS

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
MANIFEST = "_manifest.json"


def amount_text(minor: int, currency: str) -> str:
    decimals = DECIMALS[currency]
    digits = str(abs(minor)).rjust(decimals + 1, "0")
    text = f"{digits[:-decimals]}.{digits[-decimals:]}" if decimals else digits
    return f"-{text}" if minor < 0 else text


def to_minor(text: str, currency: str) -> int:
    return int(text.replace(".", ""))


def time_text(milliseconds: int) -> str:
    moment = EPOCH + timedelta(milliseconds=milliseconds)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def day_start(day: date) -> int:
    """The first moment of a day in milliseconds.

    With fold=0, a midnight that is skipped gives the moment of the change of the clock, and one that
    happens twice gives the first.
    """
    zone = ZoneInfo(settings.export_timezone)
    midnight = datetime(day.year, day.month, day.day, tzinfo=zone, fold=0)
    return (midnight.astimezone(UTC) - EPOCH) // timedelta(milliseconds=1)


def sha256(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def read_manifest(folder: Path) -> dict | None:
    try:
        return json.loads((folder / MANIFEST).read_text())
    except (FileNotFoundError, ValueError):
        return None


def build(db: sqlite3.Connection, day: date) -> tuple[dict, dict[str, bytes]]:
    """The manifest of a day and the content of its files. One statement, so one state."""
    start, end = day_start(day), day_start(day + timedelta(days=1))
    lines = []
    totals = defaultdict(int)
    for row in db.execute(
        "SELECT p.id, p.merchant, p.currency, p.amount_minor, p.status, p.created_at, "
        "a.id, a.name, a.country FROM payments p LEFT JOIN accounts a ON a.id = p.account_id "
        "WHERE p.created_at >= ? AND p.created_at < ? ORDER BY p.created_at, p.id",
        (start, end),
    ):
        id_, merchant, currency, minor, status, created_at, account, name, country = row
        lines.append(json.dumps({
            "id": id_,
            "account": None if account is None else
            {"id": account, "name": name, "country": country},
            "merchant": merchant,
            "currency": currency,
            "amount": amount_text(minor, currency),
            "status": status,
            "created_at": time_text(created_at),
        }) + "\n")
        totals[currency] += minor

    files = []
    contents = {}
    size = settings.export_rows_per_file
    for number, first in enumerate(range(0, len(lines), size)):
        part = lines[first:first + size]
        content = gzip.compress("".join(part).encode(), 6, mtime=0)
        digest = hashlib.sha256(content).hexdigest()
        name = f"part-{number:04d}-{digest[:16]}.jsonl.gz"
        files.append({"name": name, "rows": len(part), "sha256": digest})
        contents[name] = content
    return {
        "day": str(day),
        "timezone": settings.export_timezone,
        "start": start,
        "end": end,
        "rows": len(lines),
        "totals": {c: amount_text(totals[c], c) for c in sorted(totals)},
        "files": files,
    }, contents


def replace(path: Path, content: bytes) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(temporary, "wb") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temporary, path)


def export_day(db: sqlite3.Connection, day: date) -> bool:
    """Export a day. Returns False if there was nothing to do."""
    folder = settings.export_dir / f"day={day}"
    manifest, contents = build(db, day)
    current = read_manifest(folder)
    stale = [f["name"] for f in manifest["files"] if sha256(folder / f["name"]) != f["sha256"]]
    if current == manifest and not stale:
        return False

    folder.mkdir(parents=True, exist_ok=True)
    for name in stale:
        replace(folder / name, contents[name])
    replace(folder / MANIFEST, (json.dumps(manifest, indent=2) + "\n").encode())
    keep = {MANIFEST, *contents}
    if current:
        keep |= {file["name"] for file in current.get("files", [])}
    for path in folder.iterdir():
        if path.name not in keep:
            path.unlink()
    return True


def check_day(day: date) -> str:
    folder = settings.export_dir / f"day={day}"
    if not (folder / MANIFEST).exists():
        return "missing"
    try:
        manifest = read_manifest(folder)
        rows = 0
        totals = defaultdict(int)
        for file in manifest["files"]:
            content = (folder / file["name"]).read_bytes()
            if hashlib.sha256(content).hexdigest() != file["sha256"]:
                return "damaged"
            lines = [json.loads(line) for line in gzip.decompress(content).splitlines()]
            if len(lines) != file["rows"]:
                return "damaged"
            rows += len(lines)
            for line in lines:
                totals[line["currency"]] += to_minor(line["amount"], line["currency"])
        written = {c: to_minor(text, c) for c, text in manifest["totals"].items()}
        return "ok" if rows == manifest["rows"] and written == totals else "damaged"
    except (OSError, ValueError, KeyError, TypeError, EOFError):
        return "damaged"


def main() -> int:
    parser = argparse.ArgumentParser(prog="ledger.export")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "verify"):
        command = commands.add_parser(name)
        command.add_argument("--from", dest="first", type=date.fromisoformat, required=True)
        command.add_argument("--to", dest="last", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    if args.first > args.last:
        parser.error("--from is after --to")
    days = [args.first + timedelta(days=n) for n in range((args.last - args.first).days + 1)]

    if args.command == "verify":
        result = {"ok": [], "damaged": [], "missing": []}
        for day in days:
            result[check_day(day)].append(str(day))
        print(json.dumps(result))
        return 5 if result["damaged"] or result["missing"] else 0

    if not settings.replica_db.is_file():
        print("there is no replica", file=sys.stderr)
        return 4
    db = sqlite3.connect(f"file:{settings.replica_db}?mode=ro", uri=True, timeout=30)
    result = {"written": [], "unchanged": []}
    for day in days:
        result["written" if export_day(db, day) else "unchanged"].append(str(day))
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
SOLUTION_EOF
