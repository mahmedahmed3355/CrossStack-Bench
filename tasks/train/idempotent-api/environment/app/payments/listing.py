"""Pages of payments, the newest first."""

import base64

from payments import db


class BadCursor(Exception):
    pass


def page(merchant: str, status: str | None, limit: int, cursor: str | None) -> tuple[list, str | None]:
    """The payments of a page, and the cursor for the next one or None."""
    offset = int(base64.b64decode(cursor)) if cursor else 0
    query, values = "SELECT * FROM payments WHERE merchant = ?", [merchant]
    if status is not None:
        query, values = f"{query} AND status = ?", [*values, status]
    with db.reading() as connection:
        rows = connection.execute(f"{query} ORDER BY created_at DESC LIMIT ? OFFSET ?", [*values, limit, offset]).fetchall()
    return rows, base64.b64encode(str(offset + limit).encode()).decode() if rows else None
