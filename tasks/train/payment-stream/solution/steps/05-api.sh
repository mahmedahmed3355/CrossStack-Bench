#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone api: keyset pages, exact amounts, validated and idempotent writes.
set -e

cat > /app/ledger/api/replica.py <<'SOLUTION_EOF'
"""Read access to the replica for the routes."""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException

from ledger.config import settings
from ledger.money import DECIMALS

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class Replica:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def rows(self, sql: str, args=()) -> list[sqlite3.Row]:
        return self.db.execute(sql, args).fetchall()


def replica() -> Iterator[Replica]:
    """A dependency: one connection per request, and a 503 whenever the database fails."""
    db = None
    try:
        db = sqlite3.connect(
            f"file:{settings.replica_db}?mode=ro", uri=True, timeout=5, check_same_thread=False
        )
        db.row_factory = sqlite3.Row
        yield Replica(db)
    except sqlite3.Error:
        raise HTTPException(503, "the replica is not available") from None
    finally:
        if db is not None:
            db.close()


def amount_text(minor: int, currency: str) -> str:
    decimals = DECIMALS[currency]
    digits = str(abs(minor)).rjust(decimals + 1, "0")
    text = f"{digits[:-decimals]}.{digits[-decimals:]}" if decimals else digits
    return f"-{text}" if minor < 0 else text


def time_text(milliseconds: int) -> str:
    moment = EPOCH + timedelta(milliseconds=milliseconds)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")
SOLUTION_EOF

cat > /app/ledger/api/payments.py <<'SOLUTION_EOF'
"""Reading payments from the replica."""

import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response

from ledger.api.replica import EPOCH, Replica, amount_text, replica, time_text
from ledger.config import settings

router = APIRouter()

Db = Annotated[Replica, Depends(replica)]


def show(row) -> dict:
    return {
        "id": row["id"],
        "account_id": row["account_id"],
        "merchant": row["merchant"],
        "currency": row["currency"],
        "amount": amount_text(row["amount_minor"], row["currency"]),
        "status": row["status"],
        "created_at": time_text(row["created_at"]),
    }


def to_milliseconds(name: str, text: str | None) -> int | None:
    """A time as the first whole millisecond that is not before it."""
    if text is None:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        moment = None
    if moment is None or moment.tzinfo is None:
        raise HTTPException(422, f"{name} must be an ISO 8601 time with an offset")
    return -((EPOCH - moment) // timedelta(milliseconds=1))


# --- cursors -----------------------------------------------------------------------------


def sign(payload: bytes) -> bytes:
    return hmac.digest(settings.cursor_secret.encode(), payload, "sha256")


def make_cursor(filters: list, created_at: int, id_: str) -> str:
    payload = json.dumps([filters, created_at, id_]).encode()
    return base64.urlsafe_b64encode(sign(payload) + payload).decode()


def read_cursor(cursor: str, filters: list) -> tuple[int, str]:
    try:
        raw = base64.b64decode(cursor.encode(), altchars=b"-_", validate=True)
        signature, payload = raw[:32], raw[32:]
        # Several texts can decode to the same bytes; only the one we made counts.
        if (hmac.compare_digest(signature, sign(payload))
                and base64.urlsafe_b64encode(raw).decode() == cursor):
            made_for, created_at, id_ = json.loads(payload)
            if made_for == filters:
                return created_at, id_
    except ValueError:
        pass
    raise HTTPException(400, "invalid cursor")


# --- routes ------------------------------------------------------------------------------


@router.get("/payments")
def list_payments(
    db: Db,
    account_id: str | None = None,
    status: str | None = None,
    currency: str | None = None,
    from_: Annotated[str | None, Query(alias="from")] = None,
    to: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
):
    first, last = to_milliseconds("from", from_), to_milliseconds("to", to)
    filters = [account_id, status, currency, first, last]
    conditions = ["account_id = ?", "status = ?", "currency = ?", "created_at >= ?", "created_at < ?"]
    used = [(sql, value) for sql, value in zip(conditions, filters) if value is not None]
    where = [sql for sql, _ in used]
    values = [value for _, value in used]
    if cursor is not None:
        where.append("(created_at, id) < (?, ?)")
        values += read_cursor(cursor, filters)
    rows = db.rows(
        f"SELECT * FROM payments {'WHERE ' + ' AND '.join(where) if where else ''} "
        "ORDER BY created_at DESC, id DESC LIMIT ?",
        (*values, limit + 1),
    )
    page = rows[:limit]
    more = len(rows) > limit
    return {
        "payments": [show(row) for row in page],
        "next_cursor":
            make_cursor(filters, page[-1]["created_at"], page[-1]["id"]) if more else None,
    }


def matches(header: str, etag: str) -> bool:
    tags = [tag.strip().removeprefix("W/") for tag in header.split(",")]
    return "*" in tags or etag in tags


@router.get("/payments/{payment_id}")
def get_payment(
    payment_id: str,
    db: Db,
    response: Response,
    if_none_match: Annotated[str | None, Header()] = None,
):
    rows = db.rows("SELECT * FROM payments WHERE id = ?", (payment_id,))
    if not rows:
        raise HTTPException(404, "payment not found")
    payment = show(rows[0])
    digest = hashlib.sha256(json.dumps(payment).encode()).hexdigest()
    etag = f'"{digest[:32]}"'
    if if_none_match is not None and matches(if_none_match, etag):
        return Response(status_code=304, headers={"ETag": etag})
    response.headers["ETag"] = etag
    return payment
SOLUTION_EOF

cat > /app/ledger/api/accounts.py <<'SOLUTION_EOF'
"""Account balances from the replica."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from ledger.api.replica import Replica, amount_text, replica

router = APIRouter()


@router.get("/accounts/{account_id}/balance")
def balance(account_id: str, db: Annotated[Replica, Depends(replica)]):
    # One statement, so that the account and its sums are from the same moment.
    rows = db.rows(
        "SELECT p.status, p.currency, sum(p.amount_minor) AS total FROM accounts a "
        "LEFT JOIN payments p ON p.account_id = a.id AND p.status IN ('settled', 'pending') "
        "WHERE a.id = ? GROUP BY p.status, p.currency ORDER BY p.currency",
        (account_id,),
    )
    if not rows:
        raise HTTPException(404, "account not found")
    result = {"account_id": account_id, "settled": {}, "pending": {}}
    for status, currency, total in rows:
        if status is not None:
            result[status][currency] = amount_text(total, currency)
    return result
SOLUTION_EOF

cat > /app/ledger/api/events.py <<'SOLUTION_EOF'
"""Accepting payment events into the log."""

import asyncio
import json
import math
import re
import sqlite3
import time
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ledger.config import settings
from ledger.log import Log
from ledger.money import DECIMALS

router = APIRouter()
log = Log()

TOPIC = "payment-events"
MAX_BODY = 1024 * 1024
AMOUNT = re.compile(r"-?[0-9]+(?:\.([0-9]+))?")

Name = Annotated[str, Field(min_length=1, max_length=64)]


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: Name
    merchant: Name
    currency: str
    amount: str
    time: Annotated[int, Field(ge=0, lt=2**53)]

    @model_validator(mode="after")
    def amount_fits_currency(self):
        match = AMOUNT.fullmatch(self.amount)
        if self.currency not in DECIMALS:
            raise ValueError("unknown currency")
        if not match or len(match[1] or "") > DECIMALS[self.currency] or len(self.amount) > 20:
            raise ValueError("invalid amount")
        return self


class Events(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    events: Annotated[list[Event], Field(min_length=1, max_length=500)]


# --- rate limit --------------------------------------------------------------------------


class Buckets:
    """A token bucket per client. Used from the event loop only."""

    def __init__(self, rate: float, burst: int):
        self.rate = rate
        self.burst = burst
        self.clients: dict[str, tuple[float, float]] = {}

    def take(self, client: str) -> float:
        """Take a token and return 0, or the seconds until there is one."""
        if self.rate <= 0:
            return 0
        now = time.monotonic()
        if len(self.clients) > 10_000:
            full = self.burst / self.rate
            self.clients = {c: v for c, v in self.clients.items() if now - v[1] < full}
        tokens, updated = self.clients.get(client, (self.burst, now))
        tokens = min(self.burst, tokens + (now - updated) * self.rate)
        if tokens < 1:
            self.clients[client] = (tokens, now)
            return (1 - tokens) / self.rate
        self.clients[client] = (tokens - 1, now)
        return 0


buckets = Buckets(settings.rate_per_second, settings.rate_burst)


# --- storing -----------------------------------------------------------------------------


def append_all(events: list[dict]) -> dict:
    positions = []
    for event in events:
        partition, offset = log.append(TOPIC, event["merchant"], json.dumps(event).encode())
        positions.append({"partition": partition, "offset": offset})
    return {"accepted": len(positions), "positions": positions}


def append_once(key: str, events: list[dict]) -> tuple[int, dict]:
    """Status and body. The write lock of the database makes equal requests wait for each other."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(settings.api_db, timeout=60, isolation_level=None)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS requests (key TEXT PRIMARY KEY, events, answer)")
        request = json.dumps(events, sort_keys=True)
        known = db.execute("SELECT events, answer FROM requests WHERE key = ?", (key,)).fetchone()
        if known:
            db.execute("ROLLBACK")
            if known[0] != request:
                raise HTTPException(409, "the idempotency key was used for other events")
            return 200, json.loads(known[1])
        answer = append_all(events)
        db.execute("INSERT INTO requests VALUES (?, ?, ?)", (key, request, json.dumps(answer)))
        db.execute("COMMIT")
        return 201, answer
    finally:
        db.close()


async def read_body(request: Request) -> bytes:
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            raise HTTPException(413, "the body is too large")
    return body


@router.post("/events", status_code=201)
async def post_events(request: Request, response: Response):
    client = request.headers.get("x-client-id") or (request.client.host if request.client else "")
    wait = buckets.take(client)
    if wait > 0:
        raise HTTPException(429, "too many requests", {"Retry-After": str(math.ceil(wait))})
    try:
        events = Events.model_validate_json(await read_body(request)).model_dump()["events"]
    except ValidationError as error:
        detail = [{"loc": e["loc"], "msg": e["msg"]} for e in error.errors()[:20]]
        raise HTTPException(422, detail) from None

    key = request.headers.get("idempotency-key")
    if key is None:
        return await asyncio.to_thread(append_all, events)
    response.status_code, answer = await asyncio.to_thread(append_once, key, events)
    return answer
SOLUTION_EOF
