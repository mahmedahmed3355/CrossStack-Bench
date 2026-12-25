"""Creates payments, and remembers the replies by Idempotency-Key."""

import json
import time
import uuid

from fastapi import HTTPException

from payments import bank, conditional, db

Reply = tuple[int, bytes, dict[str, str]]
replies: dict[str, str] = {}


def prepare() -> None:
    """Runs when a server process starts."""


def create_payment(merchant: str, key: str, payment: dict) -> Reply:
    """Returns the status, the body and the headers of the reply."""
    if key in replies:
        with db.reading() as connection:
            row = db.find_payment(connection, merchant, replies[key])
        return 200, json.dumps(db.public(row)).encode(), {}

    payment_id = uuid.uuid4().hex
    try:
        approved = bank.charge(payment_id, payment["amount"], payment["currency"])
    except bank.BankError as error:
        raise HTTPException(502, "the bank did not answer, try again with the same key") from error
    if not approved:
        raise HTTPException(402, "the bank declined the payment")
    row = {**payment, "id": payment_id, "merchant": merchant, "status": "captured", "created_at": int(time.time())}
    with db.transaction() as connection:
        db.insert_payment(connection, row)
        stored = db.find_payment(connection, merchant, payment_id)
    replies[key] = payment_id
    headers = {"Location": f"/payments/{payment_id}", "ETag": conditional.etag(stored)}
    return 201, json.dumps(db.public(stored)).encode(), headers
