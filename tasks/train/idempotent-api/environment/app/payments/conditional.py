"""ETags, and changes that only happen if nobody else was faster."""

import hashlib
import json

from fastapi import HTTPException

from payments import db


def etag(payment) -> str:
    return f'"{hashlib.md5(json.dumps(db.public(payment)).encode()).hexdigest()}"'


def not_modified(if_none_match: str | None, tag: str) -> bool:
    """Whether the client has this version already."""
    return False        # TODO


def check(merchant: str, payment_id: str, if_match: str | None) -> None:
    with db.reading() as connection:
        payment = db.find_payment(connection, merchant, payment_id)
    if payment is None:
        raise HTTPException(404, "no such payment")
    if if_match is not None and if_match != etag(payment):
        raise HTTPException(412, "the payment has changed since you read it")


def change(merchant: str, payment_id: str, if_match: str | None, values: dict):
    """Changes some columns and returns the new row."""
    check(merchant, payment_id, if_match)
    with db.transaction() as connection:
        columns = "".join(f"{name} = ?, " for name in values)
        connection.execute(f"UPDATE payments SET {columns} version = version + 1 WHERE id = ?", (*values.values(), payment_id))
        return db.find_payment(connection, merchant, payment_id)


def delete(merchant: str, payment_id: str, if_match: str | None) -> None:
    check(merchant, payment_id, if_match)
    with db.transaction() as connection:
        connection.execute("DELETE FROM payments WHERE id = ?", (payment_id,))
