"""Prediction routes."""

from functools import partial
from typing import Annotated

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

router = APIRouter()

Number = Annotated[float, Field(strict=True, allow_inf_nan=False)]


class PredictRequest(BaseModel):
    rows: list[dict[str, Number]] = Field(min_length=1, max_length=256)


@router.get("/models/{name}")
async def model_status(name: str, request: Request):
    return await request.app.state.store.status(name)


@router.post("/models/{name}/predict")
async def predict(name: str, body: PredictRequest, request: Request, response: Response):
    state = request.app.state
    bundle = await state.store.get(name)
    vectors = bundle.vectors(body.rows)
    scores, hits = await state.cache.scores(bundle, vectors, partial(state.batcher.submit, bundle))
    response.headers["X-Cache-Hits"] = str(hits)
    return {"model": name, "version": bundle.version, "scores": scores}
