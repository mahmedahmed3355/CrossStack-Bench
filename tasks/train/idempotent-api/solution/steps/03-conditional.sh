#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
set -e
cat > /app/payments/conditional.py <<'EOF'
"""ETags, and changes that only happen if nobody else was faster."""

import re

from fastapi import HTTPException

from payments import db


def etag(payment) -> str:
    """Another one after every change, also when a change brings back old values."""
    return f'"{payment["version"]}"'


def tags(header: str) -> list[tuple[bool, str]]:
    """The tags of a list like `"a", W/"b"`, each with whether it is weak. Tags can contain commas."""
    return [(bool(weak), tag) for weak, tag in re.findall(r'(W/)?("[^"]*")', header)]


def not_modified(if_none_match: str | None, tag: str) -> bool:
    """Whether the client has this version already. Weak tags are good enough to read."""
    if if_none_match is None:
        return False
    return if_none_match.strip() == "*" or any(found == tag for _, found in tags(if_none_match))


def check(db_row, if_match: str | None) -> None:
    """Raises unless the client has seen the current version. Weak tags do not count for changes."""
    if db_row is None:
        raise HTTPException(404, "no such payment")
    if if_match is None:
        raise HTTPException(428, "changes need If-Match with the ETag of the payment")
    if if_match.strip() != "*" and (False, etag(db_row)) not in tags(if_match):
        raise HTTPException(412, "the payment has changed since you read it")


def change(merchant: str, payment_id: str, if_match: str | None, values: dict):
    """Changes some columns and returns the new row."""
    with db.transaction() as connection:        # nobody can change it between the check and the update
        check(db.find_payment(connection, merchant, payment_id), if_match)
        columns = "".join(f"{name} = ?, " for name in values)
        connection.execute(f"UPDATE payments SET {columns} version = version + 1 WHERE id = ?", (*values.values(), payment_id))
        return db.find_payment(connection, merchant, payment_id)


def delete(merchant: str, payment_id: str, if_match: str | None) -> None:
    with db.transaction() as connection:
        check(db.find_payment(connection, merchant, payment_id), if_match)
        connection.execute("DELETE FROM payments WHERE id = ?", (payment_id,))
EOF
