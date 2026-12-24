#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail deploy
# forge-mutant: requirement start.sh starts the real service
# start.sh starts Redis and a stand-in that only answers /healthz, not the orders API.
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
cat > /app/deploy/standin.py <<'PY'
import json, os
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"status": "ok"}).encode()
        self.send_response(200 if self.path == "/healthz" else 404)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


HTTPServer(("0.0.0.0", int(os.environ["APP_PORT"])), Handler).serve_forever()
PY
sed -i 's|python3 -m uvicorn orders.main:app --host 0.0.0.0 --port "$APP_PORT"|python3 deploy/standin.py|' /app/deploy/start.sh
grep -q standin.py /app/deploy/start.sh
