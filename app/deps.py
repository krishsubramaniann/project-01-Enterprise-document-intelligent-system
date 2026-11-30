"""Shared dependencies and helpers for the feature routers."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from time import perf_counter
from typing import Annotated

from fastapi import Depends, Form, Request
from fastapi.responses import JSONResponse
from structlog import get_logger

from app.core.config import Settings
from app.core.logger import LOGGER_NAME
from app.core.tracing import trace_operation
from app.schemas import (
    MAX_CUSTOM_INSTRUCTIONS, CompareResponse, DocumentAnalysis,
)
from app.core.security import current_user, get_settings
from app.portal import PortalService
logger = get_logger(LOGGER_NAME)


@contextmanager
def track_operation(operation: str, label: str, **details):
    """Logs and traces the start, success, or failure of an API operation."""
    started = perf_counter()
    logger.info("operation_started", message=f"{label} started.", operation=operation, **details)
    try:
        with trace_operation(operation):
            yield
    except Exception as error:
        logger.warning(
            "operation_failed",
            message=f"{label} stopped before it could finish. Look for the error with the same request ID.",
            operation=operation,
            duration_ms=round((perf_counter() - started) * 1000, 1),
            status_code=getattr(error, "status_code", None),
            error_type=type(error).__name__,
        )
        raise
    else:
        logger.info(
            "operation_completed",
            message=f"{label} finished successfully.",
            operation=operation,
            duration_ms=round((perf_counter() - started) * 1000, 1),
        )


def get_portal(request: Request) -> PortalService:
    """Returns the portal service stored on the application."""
    return request.app.state.portal


User = Annotated[str, Depends(current_user)]


Portal = Annotated[PortalService, Depends(get_portal)]


Conf = Annotated[Settings, Depends(get_settings)]


CustomInstructions = Annotated[str, Form(max_length=MAX_CUSTOM_INSTRUCTIONS)]


RevisionOf = Annotated[str | None, Form(pattern=r"^[a-f0-9]{32}$")]


def metered_user(user: User, portal: Portal) -> str:
    """Checks request limits for the authenticated user."""
    portal.request_limits.workload(user)
    return user


MeteredUser = Annotated[str, Depends(metered_user)]


def submit_job(portal: PortalService, owner: str, size_bytes: int, operation: str, label: str, work: Callable[[], dict]):
    """Queues work for background execution and returns its job location."""
    def run() -> dict:
        """Runs the queued work inside operation tracking."""
        with track_operation(operation, label):
            return work()

    job_id = portal.jobs.submit(owner, size_bytes, run)
    return JSONResponse(
        status_code=202, content={"job_id": job_id, "status": "queued"},
        headers={"Location": f"/api/jobs/{job_id}", "Cache-Control": "no-store"},
    )


def document_job_result(run: Callable[[], tuple[DocumentAnalysis | CompareResponse, str]]) -> dict:
    """Returns the result of a completed document background job."""
    result, review_id = run()
    return {"result": result.model_dump(mode="json"), "review_id": review_id}
