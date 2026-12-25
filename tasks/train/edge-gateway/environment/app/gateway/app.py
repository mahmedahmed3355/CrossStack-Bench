"""The gateway: how the parts fit together. Do not change; the parts are in the other modules."""

from gateway import proxy
from gateway.cache import Cache
from gateway.flight import SingleFlight
from gateway.http import Request, Response, json_response
from gateway.ratelimit import RateLimiter
from gateway.telemetry import Telemetry


class Gateway:
    def __init__(self, routes: list[dict], cache_entries: int = 100):
        self.routes = routes
        self.cache = Cache(cache_entries)
        self.flight = SingleFlight()
        self.limiter = RateLimiter()
        self.telemetry = Telemetry()

    def handle(self, request: Request) -> Response:
        if request.method == "GET" and request.path == "/metrics":
            return Response(200, [("Content-Type", "text/plain; version=0.0.4")], self.telemetry.render().encode())
        route = proxy.match(self.routes, request.path)
        if route is None:
            self.telemetry.request(None, 404)
            return json_response(404, {"error": "no route"})
        allowed, extra = self.limiter.check(route, request)
        if not allowed:
            self.telemetry.request(route["name"], 429)
            return json_response(429, {"error": "rate limited"}).with_headers(extra)
        response, result = self.cache.serve(
            route, request, lambda r: self.flight.run(route, r, lambda: self._forward(route, r)))
        if result is not None:
            self.telemetry.cache(route["name"], result)
        response = response.with_headers(extra)
        self.telemetry.request(route["name"], response.status)
        return response

    def _forward(self, route: dict, request: Request) -> Response:
        self.telemetry.upstream(route["name"])
        return proxy.forward(route, request)
