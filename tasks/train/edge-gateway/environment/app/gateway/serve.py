"""python -m gateway.serve [routes.json] [port]: the gateway behind a plain HTTP server."""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from gateway.app import Gateway
from gateway.http import Request

gateway = Gateway(json.load(open(sys.argv[1] if len(sys.argv) > 1 else "routes.json")))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _any(self):
        path, _, query = self.path.partition("?")
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        answer = gateway.handle(Request(self.command, path, query, list(self.headers.items()), body,
                                        self.client_address[0]))
        self.send_response(answer.status)
        for name, value in answer.headers:
            if name.lower() != "content-length":
                self.send_header(name, value)
        self.send_header("Content-Length", str(len(answer.body)))
        self.end_headers()
        self.wfile.write(answer.body)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = _any


if __name__ == "__main__":
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8080
    print(f"gateway on http://127.0.0.1:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
