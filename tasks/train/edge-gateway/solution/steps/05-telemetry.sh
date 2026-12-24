#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone telemetry: the documented page with every route, sorted, and counts kept under a lock.
set -e

cat > /app/gateway/telemetry.py <<'PY'
"""The gateway's /metrics page."""

import threading
from collections import Counter

RESULTS = ("hit", "miss", "revalidated")


class Telemetry:
    def __init__(self):
        self.lock = threading.Lock()
        self.requests = Counter()       # (route, status) -> n
        self.cache_results = Counter()  # (route, result) -> n
        self.upstreams = Counter()      # route -> n

    def request(self, route, code: int) -> None:
        with self.lock:
            self.requests[("none" if route is None else route, int(code))] += 1

    def cache(self, route: str, result: str) -> None:
        with self.lock:
            self.cache_results[(route, result)] += 1

    def upstream(self, route: str) -> None:
        with self.lock:
            self.upstreams[route] += 1

    def render(self) -> str:
        with self.lock:
            requests, results, upstreams = dict(self.requests), dict(self.cache_results), dict(self.upstreams)
        lines = ["# HELP gateway_requests_total Requests answered, by route and status code.",
                 "# TYPE gateway_requests_total counter"]
        for (route, code), n in sorted(requests.items()):
            lines.append(f'gateway_requests_total{{route="{route}",code="{code}"}} {n}')
        lines += ["# HELP gateway_cache_total Cache lookups, by route and result.", "# TYPE gateway_cache_total counter"]
        for (route, result), n in sorted(results.items(), key=lambda item: (item[0][0], RESULTS.index(item[0][1]))):
            lines.append(f'gateway_cache_total{{route="{route}",result="{result}"}} {n}')
        lines += ["# HELP gateway_upstream_requests_total Requests sent upstream, by route.",
                  "# TYPE gateway_upstream_requests_total counter"]
        for route, n in sorted(upstreams.items()):
            lines.append(f'gateway_upstream_requests_total{{route="{route}"}} {n}')
        return "".join(line + "\n" for line in lines)
PY
