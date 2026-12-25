"""The gateway's /metrics page."""

from collections import Counter


class Telemetry:
    def __init__(self):
        self.requests = Counter()
        self.cache_results = Counter()
        self.upstreams = Counter()

    def request(self, route, code: int) -> None:
        if route is not None:
            self.requests[(route, str(code))] += 1

    def cache(self, route: str, result: str) -> None:
        self.cache_results[(route, result)] += 1

    def upstream(self, route: str) -> None:
        self.upstreams[route] += 1

    def render(self) -> str:
        lines = ["# HELP gateway_requests_total Requests answered, by route and status code.",
                 "# TYPE gateway_requests_total counter"]
        for (route, code), n in sorted(self.requests.items()):
            lines.append(f'gateway_requests_total{{code="{code}",route="{route}"}} {n}')
        lines += ["# HELP gateway_cache_total Cache lookups, by route and result.", "# TYPE gateway_cache_total counter"]
        for (route, result), n in sorted(self.cache_results.items()):
            lines.append(f'gateway_cache_total{{route="{route}",result="{result}"}} {n}')
        for route, n in sorted(self.upstreams.items()):
            lines.append(f'gateway_upstream_requests_total{{route="{route}"}} {n}')
        return "\n".join(lines)
