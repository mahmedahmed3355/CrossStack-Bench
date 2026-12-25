#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone routing: longest prefix on a / boundary, a path that is never empty, the client chain kept, hop-by-hop headers dropped both ways, 504 for a timeout.
set -e

cat > /app/gateway/proxy.py <<'PY'
"""Routing: which route a request takes, and how it is sent upstream."""

from gateway import upstream
from gateway.http import HOP_BY_HOP, Request, Response, json_response


def _matches(prefix: str, path: str) -> bool:
    return prefix == "/" or path == prefix or path.startswith(prefix + "/")


def match(routes: list[dict], path: str):
    """The route with the longest matching prefix, or None."""
    best = None
    for route in routes:
        if _matches(route["prefix"], path) and (best is None or len(route["prefix"]) > len(best["prefix"])):
            best = route
    return best


def target(route: dict, path: str, query: str) -> str:
    """The path and query string sent upstream."""
    prefix = route["prefix"]
    if route.get("strip_prefix") and prefix != "/":
        path = path[len(prefix):] or "/"
    return path + ("?" + query if query else "")


def _without_hop_by_hop(headers) -> list:
    named = {token.strip().lower() for name, value in headers if name.lower() == "connection"
             for token in value.split(",") if token.strip()}
    return [(k, v) for k, v in headers if k.lower() not in HOP_BY_HOP and k.lower() not in named]


def request_headers(headers, client_ip: str, upstream_host: str) -> list:
    """The headers sent upstream."""
    replaced = ("host", "x-forwarded-for", "x-forwarded-host")
    out = [(k, v) for k, v in _without_hop_by_hop(headers) if k.lower() not in replaced]
    chain = [v for k, v in headers if k.lower() == "x-forwarded-for"] + [client_ip]
    out += [("Host", upstream_host), ("X-Forwarded-For", ", ".join(chain))]
    original = next((v for k, v in headers if k.lower() == "host"), None)
    if original is not None:
        out.append(("X-Forwarded-Host", original))
    return out


def response_headers(headers) -> list:
    """The upstream's headers that go back to the client."""
    return _without_hop_by_hop(headers)


def forward(route: dict, request: Request) -> Response:
    """Send the request to the route's upstream and return its answer, or the gateway's own error."""
    try:
        answer = upstream.fetch(route["upstream"], request.method, target(route, request.path, request.query),
                                request_headers(request.headers, request.client_ip, upstream.host_of(route["upstream"])),
                                request.body, route.get("timeout", 10))
    except upstream.UpstreamTimeout:
        return json_response(504, {"error": "upstream timed out"})
    except upstream.UpstreamError:
        return json_response(502, {"error": "upstream unreachable"})
    return Response(answer.status, response_headers(answer.headers), answer.body)
PY
