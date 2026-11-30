"""Knowledge bases, document upload and the server dataset."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile, Response
from starlette.concurrency import run_in_threadpool
from structlog import get_logger

from app.core.config import Settings
from app.core.logger import LOGGER_NAME
from app.core.security import require_session_id
from app.features.documents.ingestion import read_upload_bytes
from app.deps import (
    Conf, MeteredUser, Portal, User, submit_job, track_operation,
)

router = APIRouter()
logger = get_logger(LOGGER_NAME)


@router.get("/dataset/session")
def saved_dataset_session(user: User, portal: Portal, response: Response) -> dict:
    """Returns the user's existing server-dataset knowledge base, if present."""
    response.headers["Cache-Control"] = "no-store"
    return {"session": portal.saved_dataset_session(user)}


@router.get("/dataset/files")
def dataset_files(user: User, portal: Portal, request: Request, response: Response) -> dict:
    """List dataset files without parsing or indexing them."""
    response.headers["Cache-Control"] = "no-store"
    files = [path.relative_to(portal.settings.dataset_dir).as_posix() for path in portal.document_ingestion.dataset_files()]
    request.state.request_log_details = {"file_count": len(files)}
    return {"files": files}


@router.post("/dataset/knowledge-bases", status_code=202)
def create_dataset_knowledge_base(
    user: MeteredUser, portal: Portal, name: Annotated[str, Query(max_length=80)],
) -> Response:
    """Queue creation and indexing of a named knowledge base from the dataset."""
    name = name.strip()
    if not name:
        raise HTTPException(422, "Enter a name for the knowledge base.")
    return submit_job(portal, user, 0, "create_dataset_knowledge_base", "Dataset knowledge base creation", lambda: {
        "result": portal.create_dataset_knowledge_base(user, name),
    })


@router.get("/sessions")
def list_sessions(user: User, portal: Portal, request: Request, response: Response) -> dict:
    """Lists sessions."""
    response.headers["Cache-Control"] = "no-store"
    sessions = portal.list_knowledge_bases(user)
    request.state.request_log_details = {"knowledge_base_count": len(sessions)}
    return {"sessions": sessions}


@router.post("/sessions", status_code=201)
def create_session(
    user: User, portal: Portal, name: Annotated[str, Query(max_length=80)] = "My Knowledge Base",
) -> dict:
    """Creates session."""
    return portal.create_session(user, name)


@router.get("/sessions/{session_id}")
def session_detail(session_id: str, user: User, portal: Portal, response: Response) -> dict:
    """Returns details for an owned knowledge base."""
    response.headers["Cache-Control"] = "no-store"
    return portal.session_detail(require_session_id(session_id), user)


@router.delete(
    "/sessions/{session_id}",
    status_code=204,
    response_class=Response,
    response_model=None,
)
def delete_session(session_id: str, user: User, portal: Portal):
    """Deletes session."""
    portal.index.delete_session(
        require_session_id(session_id), user
    )
    return Response(status_code=204)


@router.delete(
    "/sessions/{session_id}/documents/{document_hash}",
    status_code=204,
    response_class=Response,
    response_model=None,
)
def delete_document(session_id: str, document_hash: str, user: User, portal: Portal):
    """Deletes document."""
    session_id = require_session_id(session_id)
    if not document_hash.isascii() or len(document_hash) != 64 or any(
        character not in "0123456789abcdef" for character in document_hash
    ):
        raise HTTPException(status_code=400, detail="Invalid document ID")
    portal.index.delete_document(session_id, user, document_hash)
    return Response(status_code=204)


@router.get("/sessions/{session_id}/documents/{document_hash}/pages/{page}")
def document_source_page(
    session_id: str,
    document_hash: str,
    page: int,
    user: User,
    portal: Portal,
    response: Response,
) -> dict:
    """Returns extracted text for a requested source page."""
    session_id = require_session_id(session_id)
    if not document_hash.isascii() or len(document_hash) != 64 or any(
        character not in "0123456789abcdef" for character in document_hash
    ):
        raise HTTPException(status_code=400, detail="Invalid document ID")
    response.headers["Cache-Control"] = "no-store"
    return portal.index.document_page(session_id, user, document_hash, page)


async def read_document_batch(files: list[UploadFile], settings: Settings) -> list[tuple[str, bytes]]:
    if not files or len(files) > settings.max_files_per_request:
        raise HTTPException(status_code=400, detail=f"Upload 1–{settings.max_files_per_request} files")
    return [await read_upload_bytes(file, settings) for file in files]


@router.post("/sessions/from-uploads", status_code=202)
async def create_uploaded_knowledge_base(
    user: MeteredUser, portal: Portal, settings: Conf,
    name: Annotated[str, Form(min_length=1, max_length=80)], files: Annotated[list[UploadFile], File()],
) -> Response:
    """Queue a named knowledge base from multiple uploaded files."""
    name = name.strip()
    if not name:
        raise HTTPException(422, "Enter a name for the knowledge base.")
    uploads = await read_document_batch(files, settings)
    size = sum(len(content) for _, content in uploads)
    return submit_job(portal, user, size, "create_uploaded_knowledge_base", "Uploaded knowledge base creation", lambda: {
        "result": portal.create_uploaded_knowledge_base(user, name, uploads),
    })


@router.post("/sessions/{session_id}/documents", response_model=None, responses={202: {"description": "Indexing job queued"}})
async def upload_documents(
    session_id: str,
    user: MeteredUser,
    portal: Portal,
    settings: Conf,
    files: list[UploadFile] = File(...),
) -> dict | Response:
    """Accepts uploaded documents and starts indexing them."""
    require_session_id(session_id)
    portal.warehouse.owned(session_id, user)  # Authorization before processing uploaded bytes.
    with track_operation("upload_documents", "Document upload", file_count=len(files)):
        uploads = await read_document_batch(files, settings)
        size = sum(len(content) for _, content in uploads)
        if size >= settings.background_job_bytes:
            return submit_job(portal, user, size, "upload_documents_job", "Document indexing", lambda: {
                "result": portal.ingest_uploads(session_id, user, uploads),
            })
        return await run_in_threadpool(portal.ingest_uploads, session_id, user, uploads)


@router.post("/sessions/{session_id}/dataset", status_code=202)
def load_dataset(session_id: str, user: MeteredUser, portal: Portal) -> Response:
    """Index files from the server's configured dataset directory."""
    session_id = require_session_id(session_id)
    portal.warehouse.owned(session_id, user)
    return submit_job(portal, user, 0, "load_dataset", "Server dataset indexing", lambda: {
        "result": dict(portal.ingest_dataset(session_id, user), session_id=session_id),
    })
