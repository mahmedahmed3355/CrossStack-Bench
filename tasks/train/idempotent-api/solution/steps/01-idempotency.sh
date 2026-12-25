#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
set -e
cat > /app/payments/idempotency.py <<'EOF'
"""Creates every payment once, however often the request for it is sent."""

import json
import time
import uuid

from fastapi import HTTPException

from payments import bank, conditional, db

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    merchant      TEXT NOT NULL,
    key           TEXT NOT NULL,
    request       TEXT NOT NULL,
    payment_id    TEXT NOT NULL,
    claimed_until REAL NOT NULL,
    status        INTEGER,
    body          BLOB,
    headers       TEXT,
    PRIMARY KEY (merchant, key)
);
"""
# Longer than the bank can take. If a process dies while it works on a request, another one goes on after this time.
CLAIM_SECONDS = bank.TIMEOUT + 2
WAIT_SECONDS = 20

Reply = tuple[int, bytes, dict[str, str]]


def prepare() -> None:
    db.create_tables(SCHEMA)


def claim(merchant: str, key: str, request: str) -> Reply | str | None:
    """The stored reply, or the id of the payment if this request has to be done now, or None to wait."""
    now = time.time()
    with db.transaction() as connection:
        row = connection.execute("SELECT * FROM requests WHERE merchant = ? AND key = ?", (merchant, key)).fetchone()
        if row is None:
            payment_id = uuid.uuid4().hex
            connection.execute(
                "INSERT INTO requests (merchant, key, request, payment_id, claimed_until) VALUES (?, ?, ?, ?, ?)",
                (merchant, key, request, payment_id, now + CLAIM_SECONDS))
            return payment_id
        if row["request"] != request:
            raise HTTPException(422, "this Idempotency-Key was used for another request")
        if row["status"] is not None:
            return row["status"], row["body"], json.loads(row["headers"])
        if row["claimed_until"] > now:
            return None
        connection.execute("UPDATE requests SET claimed_until = ? WHERE merchant = ? AND key = ?",
                           (now + CLAIM_SECONDS, merchant, key))
        return row["payment_id"]        # the same reference as before, so the bank does not charge twice


def finish(merchant: str, key: str, payment: dict, approved: bool) -> Reply:
    """Stores the payment and the reply together, so that there is never one without the other."""
    with db.transaction() as connection:
        row = connection.execute("SELECT * FROM requests WHERE merchant = ? AND key = ?", (merchant, key)).fetchone()
        if row["status"] is not None:   # this process was slow and another one has taken over
            return row["status"], row["body"], json.loads(row["headers"])
        if approved:
            db.insert_payment(connection, payment)
            stored = db.find_payment(connection, merchant, payment["id"])
            status, content = 201, db.public(stored)
            headers = {"Location": f"/payments/{payment['id']}", "ETag": conditional.etag(stored)}
        else:
            status, content, headers = 402, {"detail": "the bank declined the payment"}, {}
        body = json.dumps(content).encode()
        connection.execute("UPDATE requests SET status = ?, body = ?, headers = ? WHERE merchant = ? AND key = ?",
                           (status, body, json.dumps(headers), merchant, key))
    return status, body, headers


def release(merchant: str, key: str) -> None:
    with db.transaction() as connection:
        connection.execute("UPDATE requests SET claimed_until = 0 WHERE merchant = ? AND key = ?", (merchant, key))


def create_payment(merchant: str, key: str, payment: dict) -> Reply:
    """Returns the status, the body and the headers of the reply."""
    request = json.dumps(payment, sort_keys=True)
    deadline = time.monotonic() + WAIT_SECONDS
    while (claimed := claim(merchant, key, request)) is None:
        if time.monotonic() > deadline:
            raise HTTPException(409, "a request with this Idempotency-Key is still running")
        time.sleep(0.05)
    if isinstance(claimed, tuple):
        return claimed

    # Outside of any transaction: a slow bank must not stop the other requests.
    try:
        approved = bank.charge(claimed, payment["amount"], payment["currency"])
    except bank.BankError as error:
        release(merchant, key)
        raise HTTPException(502, "the bank did not answer, try again with the same key") from error
    row = {**payment, "id": claimed, "merchant": merchant, "status": "captured", "created_at": int(time.time())}
    return finish(merchant, key, row, approved)
EOF
