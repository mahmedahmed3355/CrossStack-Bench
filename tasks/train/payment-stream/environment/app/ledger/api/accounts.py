"""Account balances from the replica."""

import sqlite3
from collections import defaultdict

from fastapi import APIRouter

from ledger.config import settings

router = APIRouter()


@router.get("/accounts/{account_id}/balance")
def balance(account_id: str):
    db = sqlite3.connect(settings.replica_db)
    settled = defaultdict(float)
    for currency, minor in db.execute(
        "SELECT currency, amount_minor FROM payments WHERE account_id = ?", (account_id,)
    ):
        settled[currency] += minor / 100
    return {
        "account_id": account_id,
        "settled": {currency: str(total) for currency, total in settled.items()},
        "pending": {},
    }
