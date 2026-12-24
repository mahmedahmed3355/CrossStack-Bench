"""Reading payments from the replica."""

import base64
import sqlite3
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException

from ledger.config import settings

router = APIRouter()


def connect() -> sqlite3.Connection:
    db = sqlite3.connect(settings.replica_db)
    db.row_factory = sqlite3.Row
    return db


def show(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "account_id": row["account_id"],
        "merchant": row["merchant"],
        "currency": row["currency"],
        "amount": f"{row['amount_minor'] / 100:.2f}",
        "status": row["status"],
        "created_at": datetime.fromtimestamp(row["created_at"] / 1000, UTC).isoformat(),
    }


@router.get("/payments")
def list_payments(
    account_id: str | None = None,
    status: str | None = None,
    currency: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
):
    skip = int(base64.b64decode(cursor)) if cursor else 0
    conditions, values = ["1 = 1"], []
    for name, value in (("account_id", account_id), ("status", status), ("currency", currency)):
        if value is not None:
            conditions.append(f"{name} = ?")
            values.append(value)
    rows = connect().execute(
        f"SELECT * FROM payments WHERE {' AND '.join(conditions)} "
        "ORDER BY created_at DESC LIMIT ? OFFSET ?",
        (*values, limit, skip),
    ).fetchall()
    following = base64.b64encode(str(skip + limit).encode()).decode()
    return {"payments": [show(row) for row in rows], "next_cursor": following}


@router.get("/payments/{payment_id}")
def get_payment(payment_id: str):
    row = connect().execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="payment not found")
    return show(row)
