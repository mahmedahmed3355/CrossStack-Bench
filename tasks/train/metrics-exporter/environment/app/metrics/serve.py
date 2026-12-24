"""python -m metrics.serve [port]: a demo /metrics page with a few metrics that keep changing."""

import random
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from metrics import Counter, Gauge, Histogram, Registry
from metrics.exposition import CONTENT_TYPE

registry = Registry()
requests = Counter("demo_requests", "Requests handled by the demo.", ["method", "code"], registry=registry)
in_flight = Gauge("demo_in_flight", "Requests being handled right now.", registry=registry)
latency = Histogram("demo_latency_seconds", "Time to handle a request.", (0.01, 0.05, 0.1, 0.5),
                    ["method"], registry=registry)


def traffic():
    while True:
        method = random.choice(["GET", "POST"])
        in_flight.inc()
        seconds = random.expovariate(20)
        latency.labels(method=method).observe(seconds)
        requests.labels(method=method, code=random.choice(["200", "200", "500"])).inc()
        in_flight.dec()
        time.sleep(0.01)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = registry.expose().encode()
        self.send_response(200 if self.path == "/metrics" else 404)
        self.send_header("Content-Type", CONTENT_TYPE)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    for _ in range(4):
        threading.Thread(target=traffic, daemon=True).start()
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9100
    print(f"serving http://127.0.0.1:{port}/metrics")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
