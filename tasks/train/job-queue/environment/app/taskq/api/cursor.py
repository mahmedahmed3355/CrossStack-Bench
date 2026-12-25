"""Opaque page cursors, signed with CURSOR_SECRET. See docs/API.md."""

import base64
import hashlib
import hmac
import json

from taskq.config import settings


def _sign(body: str) -> str:
    return hmac.new(settings.cursor_secret.encode(), body.encode(), hashlib.sha256).hexdigest()[:16]


def make(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    body = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    return f"{body}.{_sign(body)}"


def read(cursor: str):
    """The payload of a valid cursor, or None when it was changed or made with another secret."""
    try:
        body, signature = cursor.split(".", 1)
    except ValueError:
        return None
    if not hmac.compare_digest(signature, _sign(body)):
        return None
    try:
        padding = "=" * (-len(body) % 4)
        return json.loads(base64.urlsafe_b64decode(body + padding))
    except (ValueError, json.JSONDecodeError):
        return None
