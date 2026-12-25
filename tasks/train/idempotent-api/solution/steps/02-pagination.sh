#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
set -e
cat > /app/payments/listing.py <<'EOF'
"""Pages of payments, the newest first."""

import base64
import hashlib
import hmac
import json
import os

from payments import db


class BadCursor(Exception):
    pass


def sign(text: str) -> str:
    secret = os.environ.get("CURSOR_SECRET", "for development only")
    return hmac.new(secret.encode(), text.encode(), hashlib.sha256).hexdigest()


def write_cursor(merchant: str, status: str | None, row) -> str:
    """Where the page ended, and which list it was. Not a number of rows: these move when payments come and go."""
    content = json.dumps([merchant, status, row["created_at"], row["id"]])
    text = base64.urlsafe_b64encode(content.encode()).decode()
    return f"{text}.{sign(text)}"


def read_cursor(cursor: str, merchant: str, status: str | None) -> tuple[int, str]:
    text, _, signature = cursor.partition(".")
    # The signature is about the text as it is sent: different texts can decode to the same content.
    if not hmac.compare_digest(sign(text).encode(), signature.encode()):
        raise BadCursor
    whose, which, created_at, payment_id = json.loads(base64.urlsafe_b64decode(text))
    if (whose, which) != (merchant, status):
        raise BadCursor
    return created_at, payment_id


def page(merchant: str, status: str | None, limit: int, cursor: str | None) -> tuple[list, str | None]:
    """The payments of a page, and the cursor for the next one or None."""
    query, values = "SELECT * FROM payments WHERE merchant = ?", [merchant]
    if status is not None:
        query, values = f"{query} AND status = ?", [*values, status]
    if cursor is not None:
        # Many payments have the same created_at, so the id is part of the position.
        query, values = f"{query} AND (created_at, id) < (?, ?)", [*values, *read_cursor(cursor, merchant, status)]
    with db.reading() as connection:
        rows = connection.execute(f"{query} ORDER BY created_at DESC, id DESC LIMIT ?", [*values, limit + 1]).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    return rows, write_cursor(merchant, status, rows[-1]) if more else None
EOF
