"""Accepting payment events into the log."""

import json

from fastapi import APIRouter, Request

from ledger.log import Log

router = APIRouter()
log = Log()

TOPIC = "payment-events"


@router.post("/events", status_code=201)
async def post_events(request: Request):
    body = await request.json()
    positions = []
    for event in body["events"]:
        partition, offset = log.append(TOPIC, event["merchant"], json.dumps(event).encode())
        positions.append({"partition": partition, "offset": offset})
    return {"accepted": len(positions), "positions": positions}
