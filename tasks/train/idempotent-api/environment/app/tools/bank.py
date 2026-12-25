"""A pretend bank for development: python tools/bank.py [--port 9100] [--delay 0.5]

POST /charges {"reference", "amount", "currency"} answers 200, or 402 (declined) if the amount ends in 13.
Prints every request, and whether the reference is new.
"""

import argparse
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, default=9100)
parser.add_argument("--delay", type=float, default=0)
args = parser.parse_args()
known = set()


class Bank(BaseHTTPRequestHandler):
    def do_POST(self):
        charge = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        print("again" if charge["reference"] in known else "new  ", charge, flush=True)
        known.add(charge["reference"])
        time.sleep(args.delay)
        self.send_response(402 if charge["amount"] % 100 == 13 else 200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *_):
        pass


ThreadingHTTPServer(("127.0.0.1", args.port), Bank).serve_forever()
