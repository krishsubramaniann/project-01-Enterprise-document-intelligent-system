"""Single-document analysis and saved instruction defaults."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Form, UploadFile, Response
from starlette.concurrency import run_in_threadpool
from structlog import get_logger

from app.core.logger import LOGGER_NAME
from app.schemas import (
    DocumentAnalysis, DocumentWorkflow, InstructionDefaults, InstructionPreference,
)
from app.features.documents.ingestion import read_upload_bytes
from app.deps import (
    CustomInstructions, MeteredUser, Portal, RevisionOf, User, document_job_result, submit_job, track_operation,
)

router = APIRouter()
logger = get_logger(LOGGER_NAME)


@router.post("/analyze", response_model=DocumentAnalysis, responses={202: {"description": "Analysis job queued"}})
async def analyze(
    file: UploadFile, user: MeteredUser, portal: Portal, response: Response,
    custom_instructions: CustomInstructions = "", revision_of: RevisionOf = None,
    background: Annotated[bool, Form()] = False,
) -> DocumentAnalysis | Response:
    """Accepts a document and returns or queues its analysis report."""
    with track_operation("document_analysis", "Document analysis"):
        upload = await read_upload_bytes(file, portal.analysis_settings)
        def run():
            """Runs analysis and saves the result for review."""
            return portal.analyze_upload(user, upload, custom_instructions, revision_of)

        if background or len(upload[1]) >= portal.settings.background_job_bytes:
            return submit_job(portal, user, len(upload[1]), "document_analysis_job", "Document analysis", lambda: document_job_result(run))
        result, review_id = await run_in_threadpool(run)
        response.headers["X-Review-ID"] = review_id
        response.headers["Cache-Control"] = "no-store"
        return result


@router.get("/instructions", response_model=InstructionDefaults)
def instruction_defaults(user: User, portal: Portal, response: Response) -> InstructionDefaults:
    """Returns the user's saved analysis and comparison instructions."""
    response.headers["Cache-Control"] = "no-store"
    return portal.instructions.get(user)


@router.put("/instructions/{workflow}", status_code=204)
def save_instruction_default(
    workflow: DocumentWorkflow, preference: InstructionPreference, user: User, portal: Portal
) -> Response:
    """Saves instruction default."""
    portal.instructions.save(user, workflow, preference.instructions)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
