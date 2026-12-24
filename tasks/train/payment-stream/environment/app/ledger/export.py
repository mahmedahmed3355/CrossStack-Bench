"""Daily exports of the replica. See docs/EXPORT.md."""

import argparse
import gzip
import hashlib
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta

from ledger.config import settings


def amount_text(minor: int) -> str:
    return f"{minor // 100}.{minor % 100:02d}"


def export_day(db: sqlite3.Connection, day: date) -> None:
    start = int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp() * 1000)
    end = start + 24 * 3600 * 1000
    payments = db.execute(
        "SELECT id, account_id, merchant, currency, amount_minor, status, created_at "
        "FROM payments WHERE created_at >= ? AND created_at <= ?",
        (start, end),
    ).fetchall()

    rows = []
    totals = defaultdict(int)
    for id_, account_id, merchant, currency, minor, status, created_at in payments:
        account = db.execute(
            "SELECT id, name, country FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        rows.append({
            "id": id_,
            "account": {"id": account[0], "name": account[1], "country": account[2]},
            "merchant": merchant,
            "currency": currency,
            "amount": amount_text(minor),
            "status": status,
            "created_at": datetime.fromtimestamp(created_at / 1000, UTC).isoformat(),
        })
        totals[currency] += minor

    folder = settings.export_dir / f"day={day}"
    folder.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(row) + "\n" for row in rows)
    with gzip.open(folder / "part-0000.jsonl.gz", "wt") as f:
        f.write(text)
    content = (folder / "part-0000.jsonl.gz").read_bytes()
    manifest = {
        "day": str(day),
        "timezone": settings.export_timezone,
        "start": start,
        "end": end,
        "rows": len(rows),
        "totals": {currency: amount_text(minor) for currency, minor in totals.items()},
        "files": [{
            "name": "part-0000.jsonl.gz",
            "rows": len(rows),
            "sha256": hashlib.sha256(content).hexdigest(),
        }],
    }
    (folder / "_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(prog="ledger.export")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("run")
    command.add_argument("--from", dest="first", type=date.fromisoformat, required=True)
    command.add_argument("--to", dest="last", type=date.fromisoformat, required=True)
    args = parser.parse_args()

    db = sqlite3.connect(settings.replica_db)
    written = []
    day = args.first
    while day < args.last:
        export_day(db, day)
        written.append(str(day))
        day += timedelta(days=1)
    print(json.dumps({"written": written, "unchanged": []}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
