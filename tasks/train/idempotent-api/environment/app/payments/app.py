"""The HTTP API: uvicorn payments.app:app"""

from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import FastAPI, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field

from payments import conditional, db, idempotency, listing


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.create_tables()
    idempotency.prepare()
    yield


app = FastAPI(lifespan=lifespan)
Merchant = Annotated[str, Header(alias="X-Merchant", min_length=1, max_length=50)]
IfMatch = Annotated[str | None, Header(alias="If-Match")]


class NewPayment(BaseModel):
    amount: int = Field(gt=0, strict=True)
    currency: Literal["EGP", "EUR", "USD"]
    description: str = Field(default="", max_length=200)


class Change(BaseModel):
    description: str | None = Field(default=None, max_length=200)
    status: Literal["captured", "disputed", "settled"] | None = None


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/payments")
def create(payment: NewPayment, merchant: Merchant, key: Annotated[str | None, Header(alias="Idempotency-Key")] = None):
    if key is None or not 1 <= len(key) <= 200:
        raise HTTPException(400, "Idempotency-Key is missing or longer than 200 characters")
    status, body, headers = idempotency.create_payment(merchant, key, payment.model_dump())
    return Response(body, status, headers, media_type="application/json")


@app.get("/payments")
def list_payments(
    merchant: Merchant,
    status: Literal["captured", "disputed", "settled"] | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: str | None = None,
) -> dict:
    try:
        rows, next_cursor = listing.page(merchant, status, limit, cursor)
    except listing.BadCursor:
        raise HTTPException(400, "this cursor is not one of ours, or belongs to another list") from None
    return {"items": [db.public(row) for row in rows], "next_cursor": next_cursor}


@app.get("/payments/{payment_id}")
def read(
    payment_id: str, merchant: Merchant, response: Response,
    if_none_match: Annotated[str | None, Header(alias="If-None-Match")] = None,
):
    with db.reading() as connection:
        payment = db.find_payment(connection, merchant, payment_id)
    if payment is None:
        raise HTTPException(404, "no such payment")
    tag = conditional.etag(payment)
    if conditional.not_modified(if_none_match, tag):
        return Response(status_code=304, headers={"ETag": tag})
    response.headers["ETag"] = tag
    return db.public(payment)


@app.patch("/payments/{payment_id}")
def change(payment_id: str, changes: Change, merchant: Merchant, response: Response, if_match: IfMatch = None) -> dict:
    values = {name: value for name, value in changes.model_dump().items() if value is not None}
    payment = conditional.change(merchant, payment_id, if_match, values)
    response.headers["ETag"] = conditional.etag(payment)
    return db.public(payment)


@app.delete("/payments/{payment_id}", status_code=204)
def delete(payment_id: str, merchant: Merchant, if_match: IfMatch = None) -> None:
    conditional.delete(merchant, payment_id, if_match)
