"""Requests and responses as the gateway sees them. Headers are lists of (name, value) pairs."""

import json
from dataclasses import dataclass, field

HOP_BY_HOP = ("connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
              "transfer-encoding", "upgrade")


def get(headers, name: str):
    """The first value of a header, by name in any case, or None."""
    name = name.lower()
    for key, value in headers:
        if key.lower() == name:
            return value
    return None


@dataclass(frozen=True)
class Request:
    method: str
    path: str
    query: str = ""
    headers: list = field(default_factory=list)
    body: bytes = b""
    client_ip: str = "127.0.0.1"

    def header(self, name: str):
        return get(self.headers, name)

    def with_headers(self, extra) -> "Request":
        """A copy with `extra` headers replacing any of the same names."""
        names = {k.lower() for k, _ in extra}
        return Request(self.method, self.path, self.query,
                       [(k, v) for k, v in self.headers if k.lower() not in names] + list(extra),
                       self.body, self.client_ip)


@dataclass(frozen=True)
class Response:
    status: int
    headers: list = field(default_factory=list)
    body: bytes = b""

    def header(self, name: str):
        return get(self.headers, name)

    def with_headers(self, extra) -> "Response":
        """A copy with `extra` headers replacing any of the same names."""
        names = {k.lower() for k, _ in extra}
        return Response(self.status, [(k, v) for k, v in self.headers if k.lower() not in names] + list(extra),
                        self.body)


def json_response(status: int, payload) -> Response:
    return Response(status, [("Content-Type", "application/json")], json.dumps(payload).encode())


def cache_control(value) -> dict:
    """Cache-Control directives, lower case: {"no-store": None, "max-age": "60", ...}."""
    directives = {}
    for part in (value or "").split(","):
        name, _, argument = part.strip().partition("=")
        if name:
            directives[name.strip().lower()] = argument.strip().strip('"') if argument else None
    return directives
