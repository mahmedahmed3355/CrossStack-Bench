"""A small client for the Kubernetes API. Paths are those of the REST API, objects are dictionaries."""

import http.client
import json
import os
import ssl
import urllib.parse

GROUP = "web.crossstack.dev"
APPS = f"/apis/{GROUP}/v1"


class ApiError(Exception):
    """The API server answered with an error. `code` is the HTTP status, `reason` for example "Conflict"."""

    def __init__(self, code: int, reason: str, message: str):
        super().__init__(f"{code} {reason}: {message}")
        self.code = code
        self.reason = reason


def path(prefix: str, namespace: str | None, kind: str, name: str = "", part: str = "") -> str:
    """path("/api/v1", "default", "pods", "a", "status") is /api/v1/namespaces/default/pods/a/status."""
    pieces = [prefix]
    if namespace:
        pieces.append(f"namespaces/{namespace}")
    pieces += [piece for piece in (kind, name, part) if piece]
    return "/".join(pieces)


class Kube:
    def __init__(self, server: str | None = None, token: str | None = None):
        self.server = urllib.parse.urlsplit(server or os.environ.get("KUBE_SERVER", "https://127.0.0.1:6443"))
        self.token = token or os.environ.get("KUBE_TOKEN", "admin-token")

    def _send(self, method, path, body, content_type, timeout):
        if self.server.scheme == "https":
            context = ssl._create_unverified_context()  # the local API server signs its own certificate
            connection = http.client.HTTPSConnection(self.server.netloc, timeout=timeout, context=context)
        else:
            connection = http.client.HTTPConnection(self.server.netloc, timeout=timeout)
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = content_type
        connection.request(method, path, None if body is None else json.dumps(body), headers)
        response = connection.getresponse()
        if response.status >= 400:
            text = response.read().decode(errors="replace")
            connection.close()
            try:
                status = json.loads(text)
                raise ApiError(response.status, status.get("reason", ""), status.get("message", ""))
            except (ValueError, AttributeError):
                raise ApiError(response.status, "", text[:300]) from None
        return connection, response

    def request(self, method: str, path: str, body=None, content_type: str = "application/json", timeout: float = 10):
        connection, response = self._send(method, path, body, content_type, timeout)
        try:
            return json.loads(response.read())
        finally:
            connection.close()

    def get(self, path: str) -> dict:
        return self.request("GET", path)

    def list(self, path: str, labels: dict | None = None) -> dict:
        """The whole list object: `items`, and `metadata.resourceVersion` to start a watch from."""
        if labels:
            selector = ",".join(f"{key}={value}" for key, value in labels.items())
            path += "?labelSelector=" + urllib.parse.quote(selector)
        return self.request("GET", path)

    def create(self, path: str, body: dict) -> dict:
        return self.request("POST", path, body)

    def replace(self, path: str, body: dict) -> dict:
        """Fails with 409 Conflict if somebody changed the object since `body` was read."""
        return self.request("PUT", path, body)

    def merge(self, path: str, patch: dict) -> dict:
        return self.request("PATCH", path, patch, "application/merge-patch+json")

    def delete(self, path: str, grace: int | None = None) -> dict:
        body = {"apiVersion": "v1", "kind": "DeleteOptions"}
        if grace is not None:
            body["gracePeriodSeconds"] = grace
        return self.request("DELETE", path, body)

    def watch(self, path: str, resource_version: str, seconds: int = 60):
        """Yields events ({"type": "ADDED", "object": {...}}) until the server ends the watch.

        An event of the type ERROR has a Status as its object; code 410 means that `resource_version` is too old.
        """
        query = f"?watch=1&allowWatchBookmarks=true&resourceVersion={resource_version}&timeoutSeconds={seconds}"
        connection, response = self._send("GET", path + query, None, "", seconds + 10)
        try:
            for line in response:
                yield json.loads(line)
        finally:
            connection.close()
