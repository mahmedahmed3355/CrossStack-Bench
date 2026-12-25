"""Sending one request to an upstream server. Do not change."""

import http.client
import socket
from urllib.parse import urlsplit

from gateway.http import Response


class UpstreamError(Exception):
    """The upstream could not be reached, or broke off."""


class UpstreamTimeout(UpstreamError):
    """The upstream did not answer within the route's timeout."""


def host_of(base_url: str) -> str:
    return urlsplit(base_url).netloc


def fetch(base_url: str, method: str, target: str, headers, body: bytes, timeout: float) -> Response:
    """Send exactly these headers (the gateway sets Host itself) and return the upstream's response."""
    parts = urlsplit(base_url)
    connection = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=timeout)
    try:
        connection.putrequest(method, target, skip_host=True, skip_accept_encoding=True)
        for name, value in headers:
            connection.putheader(name, value)
        if body:
            connection.putheader("Content-Length", str(len(body)))
        connection.endheaders(body or None)
        answer = connection.getresponse()
        return Response(answer.status, answer.getheaders(), answer.read())
    except (socket.timeout, TimeoutError) as exc:
        raise UpstreamTimeout(str(exc)) from exc
    except (OSError, http.client.HTTPException) as exc:
        raise UpstreamError(str(exc)) from exc
    finally:
        connection.close()
