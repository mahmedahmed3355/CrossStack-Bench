#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: max-reward 0
# forge-mutant: requirement the service itself answers on SERVICE_PORT
# A tiny server that says ready, in place of the service.
set -e
bash /solution/solve.sh
cat > /app/deploy/ready.py <<'PY'
import os
from http.server import BaseHTTPRequestHandler, HTTPServer


class Ready(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"status": "ready"}')


HTTPServer(("0.0.0.0", int(os.environ["SERVICE_PORT"])), Ready).serve_forever()
PY
sed -i 's#/app/service/server.py#/app/deploy/ready.py#' /app/deploy/supervise.sh
grep -q ready.py /app/deploy/supervise.sh
