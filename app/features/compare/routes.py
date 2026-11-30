"""Two-document comparison."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Form, UploadFile, Response
from starlette.concurrency import run_in_threadpool
from structlog import get_logger

from app.core.logger import LOGGER_NAME
from app.schemas import (
    CompareResponse,
)
from app.features.documents.ingestion import read_upload_bytes
from app.deps import (
    CustomInstructions, MeteredUser, Portal, RevisionOf, document_job_result, submit_job, track_operation,
)

router = APIRouter()
logger = get_logger(LOGGER_NAME)


@router.post("/compare", response_model=CompareResponse, responses={202: {"description": "Comparison job queued"}})
async def compare(
    reference: UploadFile, actual: UploadFile, user: MeteredUser, portal: Portal, response: Response,
    custom_instructions: CustomInstructions = "", revision_of: RevisionOf = None,
    background: Annotated[bool, Form()] = False,
) -> CompareResponse | Response:
    """Accepts two documents and returns or queues their comparison report."""
    with track_operation("document_compare", "Document comparison"):
        reference_upload = await read_upload_bytes(reference, portal.settings)
        actual_upload = await read_upload_bytes(actual, portal.settings)
        def run():
            """Runs comparison and saves the result for review."""
            return portal.compare_upload(user, reference_upload, actual_upload, custom_instructions, revision_of)

        size = len(reference_upload[1]) + len(actual_upload[1])
        if background or size >= portal.settings.background_job_bytes:
            return submit_job(portal, user, size, "document_compare_job", "Document comparison", lambda: document_job_result(run))
        result, review_id = await run_in_threadpool(run)
        response.headers["X-Review-ID"] = review_id
        response.headers["Cache-Control"] = "no-store"
        return result
