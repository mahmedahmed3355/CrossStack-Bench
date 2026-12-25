"""python -m cdc sync --source DIR --db FILE [--batch N]   |   python -m cdc compact --db FILE --below LSN"""

import argparse

from cdc import store, tombstones
from cdc.sync import run

parser = argparse.ArgumentParser(prog="cdc")
commands = parser.add_subparsers(dest="command", required=True)
sync = commands.add_parser("sync", help="apply what is new in the stream")
sync.add_argument("--source", default="data/changes")
sync.add_argument("--db", default="replica.db")
sync.add_argument("--batch", type=int, default=50)
compact = commands.add_parser("compact", help="forget old tombstones")
compact.add_argument("--db", default="replica.db")
compact.add_argument("--below", type=int, required=True, help="forget tombstones with an LSN below this")
args = parser.parse_args()

if args.command == "sync":
    print(f"{run(args.source, args.db, args.batch)} events read")
else:
    conn = store.connect(args.db)
    removed = tombstones.compact(conn, args.below)
    conn.commit()
    print(f"{removed} tombstones forgotten")
