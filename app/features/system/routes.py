"""Health check and background job status."""
from __future__ import annotations


from fastapi import APIRouter, Request, Response
from structlog import get_logger

from app.core.logger import LOGGER_NAME
from app.core.security import require_session_id
from app.deps import (
    Portal, User,
)

router = APIRouter()
logger = get_logger(LOGGER_NAME)


@router.get("/health")
def health() -> dict:
    """Returns the service health status."""
    return {"status": "ok", "service": "document-portal-v2"}


@router.get("/jobs/{job_id}")
def job_status(job_id: str, user: User, portal: Portal, request: Request, response: Response) -> dict:
    """Returns the status or result of an owned background job."""
    response.headers["Cache-Control"] = "no-store"
    job = portal.jobs.get(require_session_id(job_id), user)
    request.state.request_log_details = {"job_status": job["status"]}
    return job
