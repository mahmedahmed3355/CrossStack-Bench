"""The HTTP API: uvicorn foundry.api.main:app"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from foundry.api import health, jobs, predict
from foundry.config import settings
from foundry.serving.batcher import Batcher
from foundry.serving.cache import PredictionCache
from foundry.serving.errors import ServingError
from foundry.serving.models import ModelStore


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.store = ModelStore()
    app.state.batcher = Batcher(settings.batch_window_ms, settings.max_batch_rows)
    app.state.cache = PredictionCache()
    await app.state.batcher.start()
    yield
    await app.state.batcher.stop()
    await app.state.cache.close()


app = FastAPI(title="model-foundry", lifespan=lifespan)
app.include_router(health.router)
app.include_router(jobs.router)
app.include_router(predict.router)


@app.exception_handler(ServingError)
async def serving_error(request: Request, error: ServingError):
    return JSONResponse({"detail": str(error)}, status_code=error.status)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, error: RequestValidationError):
    detail = [{key: e[key] for key in ("type", "loc", "msg")} for e in error.errors()[:20]]
    return JSONResponse({"detail": detail}, status_code=422)
