"""Request logs, tracing and the /metrics route."""

import time

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse

from ledger.telemetry import metrics
from ledger.telemetry.logs import configure, logger


def install(app: FastAPI) -> None:
    configure()

    @app.middleware("http")
    async def record(request: Request, call_next):
        started = time.time()
        response = await call_next(request)
        seconds = time.time() - started
        metrics.observe(request.method, request.url.path, response.status_code, seconds)
        logger.info(f"{request.method} {request.url} {response.status_code} {seconds:.3f}")
        return response

    @app.get("/metrics")
    def show_metrics():
        return PlainTextResponse(metrics.render())
