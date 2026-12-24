"""The quote service: python3 /app/service/server.py

Settings come from the environment: SERVICE_PORT, WORKERS and LOAD_SECONDS. The service listens at
once and answers /ready with a 503 until it has loaded its data. It starts WORKERS worker processes.

On SIGTERM it stops listening, finishes the requests that are running, stops its workers and exits
with code 0. When it dies in any other way, the workers keep running.
"""

import hashlib
import hmac
import json
import os
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

TOKEN = os.environ.get("CONTROL_TOKEN", "")
ready = threading.Event()


def read_control() -> dict:
    """Faults for tests of the service. They need a token that is not set in production."""
    if not TOKEN:
        return {}
    control = json.loads(Path(os.environ["CONTROL_FILE"]).read_text())
    return control if hmac.compare_digest(control["token"], TOKEN) else {}


control = read_control()


def note(event: str) -> None:
    if "journal" in control:
        line = json.dumps({"event": event, "pid": os.getpid(), "time": time.time()})
        with open(control["journal"], "a") as f:
            f.write(line + "\n")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        query = {name: values[-1] for name, values in parse_qs(url.query).items()}
        if url.path == "/ready":
            loaded = ready.is_set()
            self.answer(200 if loaded else 503, {"status": "ready" if loaded else "loading"})
        elif url.path == "/quote":
            self.answer(200, {"quote": "Simple things should be simple."})
        elif url.path.startswith("/control/") and self.is_tester():
            self.control(url.path, query)
        else:
            self.answer(404, {"detail": "not found"})

    def is_tester(self) -> bool:
        return bool(TOKEN) and hmac.compare_digest(self.headers.get("X-Control-Token", ""), TOKEN)

    def control(self, path: str, query: dict) -> None:
        if path == "/control/sleep":
            time.sleep(float(query["seconds"]))
            self.answer(200, {"slept": query["seconds"]})
        elif path == "/control/whoami":
            text = f"{query['nonce']}:{os.getpid()}"
            proof = hmac.new(TOKEN.encode(), text.encode(), hashlib.sha256).hexdigest()
            self.answer(200, {"pid": os.getpid(), "proof": proof})
        else:
            self.answer(404, {"detail": "not found"})

    def answer(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def load() -> None:
    time.sleep(float(control.get("load_seconds", os.environ["LOAD_SECONDS"])))
    ready.set()
    print("ready", flush=True)


def main() -> None:
    note("start")
    print(f"starting, pid {os.getpid()}", flush=True)
    if "exit_at_start" in control:
        print("cannot load the data", file=sys.stderr, flush=True)
        sys.exit(control["exit_at_start"])

    server = ThreadingHTTPServer(("0.0.0.0", int(os.environ["SERVICE_PORT"])), Handler)
    server.daemon_threads = False
    worker = [sys.executable, str(Path(__file__).with_name("worker.py"))]
    if control.get("stubborn_workers"):
        worker.append("--stubborn")
    workers = [subprocess.Popen([*worker, str(n)]) for n in range(int(os.environ["WORKERS"]))]

    def stop(*_):
        note("term")
        if not control.get("stubborn"):
            threading.Thread(target=server.shutdown).start()

    signal.signal(signal.SIGTERM, stop)
    threading.Thread(target=load, daemon=True).start()
    server.serve_forever(poll_interval=0.1)
    server.server_close()                 # stops listening and waits for the running requests
    for process in workers:
        process.terminate()
    time.sleep(0.2)
    note("end")
    print("stopped", flush=True)


if __name__ == "__main__":
    main()
