"""Training job routes."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from foundry.jobs import queue

router = APIRouter()


class JobRequest(BaseModel):
    name: str
    config: dict
    priority: int = 0
    max_attempts: int = Field(default=3, ge=1, le=10)


@router.post("/jobs", status_code=202)
def submit(body: JobRequest):
    return queue.submit(body.name, body.config, body.priority, body.max_attempts)


@router.get("/jobs")
def listing(state: str | None = None, limit: int = 50):
    return {"jobs": queue.listing(state, limit)}


@router.get("/jobs/{job_id}")
def get(job_id: str):
    job = queue.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job


@router.post("/jobs/{job_id}/cancel")
def cancel(job_id: str):
    raise HTTPException(status_code=501, detail="not implemented")
