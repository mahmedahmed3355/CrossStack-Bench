"""Routing: which route a request takes, and how it is sent upstream."""

from gateway import upstream
from gateway.http import Request, Response, json_response

DROPPED = ("connection", "keep-alive", "transfer-encoding", "upgrade")


def match(routes: list[dict], path: str):
    """The route for a path, or None."""
    for route in routes:
        if path.startswith(route["prefix"]):
            return route
    return None


def target(route: dict, path: str, query: str) -> str:
    """The path and query string sent upstream."""
    if route.get("strip_prefix"):
        path = path[len(route["prefix"]):]
    return path + ("?" + query if query else "")


def request_headers(headers, client_ip: str, upstream_host: str) -> list:
    """The headers sent upstream."""
    out = [(k, v) for k, v in headers if k.lower() not in DROPPED and k.lower() != "host"]
    out = [(k, v) for k, v in out if k.lower() != "x-forwarded-for"]
    return out + [("Host", upstream_host), ("X-Forwarded-For", client_ip)]


def response_headers(headers) -> list:
    """The upstream's headers that go back to the client."""
    return [(k, v) for k, v in headers if k.lower() not in DROPPED]


def forward(route: dict, request: Request) -> Response:
    """Send the request to the route's upstream and return its answer, or the gateway's own error."""
    try:
        answer = upstream.fetch(route["upstream"], request.method, target(route, request.path, request.query),
                                request_headers(request.headers, request.client_ip, upstream.host_of(route["upstream"])),
                                request.body, route.get("timeout", 10))
    except upstream.UpstreamError:
        return json_response(502, {"error": "upstream unreachable"})
    return Response(answer.status, response_headers(answer.headers), answer.body)
