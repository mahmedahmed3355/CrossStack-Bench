"""The HTTP API: uvicorn ledger.api.main:app"""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ledger.api import accounts, events, payments
from ledger.telemetry import http as telemetry

app = FastAPI(title="payment-stream")
app.include_router(accounts.router)
app.include_router(events.router)
app.include_router(payments.router)
telemetry.install(app)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, error: RequestValidationError):
    detail = [{key: e[key] for key in ("type", "loc", "msg")} for e in error.errors()[:20]]
    return JSONResponse({"detail": detail}, status_code=422)


@app.get("/healthz")
def healthz():
    return {"status": "ok"}
