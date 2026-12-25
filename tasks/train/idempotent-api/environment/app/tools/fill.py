"""Sends the payments of examples/payments.jsonl: python tools/fill.py [http://127.0.0.1:8000]"""

import json
import sys
import urllib.error
import urllib.request

server = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
with open("/app/examples/payments.jsonl") as f:
    for line in f:
        example = json.loads(line)
        headers = {"X-Merchant": example["merchant"], "Idempotency-Key": example["key"], "Content-Type": "application/json"}
        request = urllib.request.Request(f"{server}/payments", json.dumps(example["payment"]).encode(), headers)
        try:
            with urllib.request.urlopen(request) as response:
                print(response.status, response.read().decode())
        except urllib.error.HTTPError as error:
            print(error.code, error.read().decode())
