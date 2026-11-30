"""General and document chat, plus saved conversations."""
from __future__ import annotations

from collections.abc import Iterator
import json
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from structlog import get_logger

from app.core.logger import LOGGER_NAME
from app.schemas import (
    AskRequest, ChatResponse, ConversationRename,
)
from app.core.security import require_session_id
from app.deps import (
    MeteredUser, Portal, User, track_operation,
)

router = APIRouter()
logger = get_logger(LOGGER_NAME)


def _chat_event_stream(events: Iterator[dict], operation: str, label: str) -> StreamingResponse:
    """Encodes chat events as server-sent events and tracks failures."""
    def encode(event: dict) -> str:
        """Encodes one event as a server-sent event frame."""
        return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    def generate():
        """Yields event frames and converts stream failures into error events."""
        try:
            with track_operation(operation, label):
                for event in events:
                    yield encode(event)
        except HTTPException as error:
            yield encode({"type": "error", "message": error.detail})
        except Exception as error:
            logger.exception(
                "chat_stream_failed", error_type=type(error).__name__,
                message="The chat stream ended unexpectedly.",
            )
            yield encode({"type": "error", "message": "The reply could not be completed. Please try again."})

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.post("/sessions/{session_id}/chat", response_model=ChatResponse)
def chat(session_id: str, data: AskRequest, user: MeteredUser, portal: Portal) -> ChatResponse:
    """Answers a question using the selected knowledge base."""
    with track_operation("document_chat", "Document chat"):
        return portal.chat(require_session_id(session_id), user, data)


@router.post("/sessions/{session_id}/chat/stream")
def stream_document_chat(
    session_id: str, data: AskRequest, user: MeteredUser, portal: Portal,
) -> StreamingResponse:
    """Streams a knowledge-base chat answer as server-sent events."""
    return _chat_event_stream(
        portal.chat_stream(require_session_id(session_id), user, data),
        "document_chat", "Document chat",
    )


@router.post("/chat", response_model=ChatResponse)
def direct_chat(data: AskRequest, user: MeteredUser, portal: Portal) -> ChatResponse:
    """Answers a general chat question without document retrieval."""
    with track_operation("document_chat", "General chat"):
        return portal.direct_chat(data, user)


@router.post("/chat/stream")
def stream_direct_chat(data: AskRequest, user: MeteredUser, portal: Portal) -> StreamingResponse:
    """Streams a general chat answer as server-sent events."""
    return _chat_event_stream(
        portal.direct_chat_stream(data, user),
        "document_chat", "General chat",
    )


@router.get("/chat/history/{conversation_id}")
def general_chat_history(conversation_id: str, user: User, portal: Portal, response: Response) -> dict:
    """Returns saved history for a general conversation."""
    response.headers["Cache-Control"] = "no-store"
    return {"history": portal.general_chat_history(user, require_session_id(conversation_id))}


@router.get("/conversations")
def list_conversations(
    user: User,
    portal: Portal,
    request: Request,
    response: Response,
    session_id: Annotated[str | None, Query(pattern=r"^[a-f0-9]{32}$")] = None,
) -> dict:
    """Lists conversations."""
    response.headers["Cache-Control"] = "no-store"
    conversations = portal.list_conversations(user, session_id)
    request.state.request_log_details = {
        "conversation_count": len(conversations),
        "chat_scope": "knowledge_base" if session_id else "general",
    }
    return {"conversations": conversations}


@router.get("/conversations/{conversation_id}")
def conversation_detail(
    conversation_id: str,
    user: User,
    portal: Portal,
    response: Response,
    session_id: Annotated[str | None, Query(pattern=r"^[a-f0-9]{32}$")] = None,
) -> dict:
    """Returns a saved conversation, optionally scoped to a knowledge base."""
    response.headers["Cache-Control"] = "no-store"
    return {
        "history": portal.get_conversation(
            user, require_session_id(conversation_id), session_id,
        )
    }


@router.put("/conversations/{conversation_id}", status_code=204)
def rename_conversation(
    conversation_id: str, data: ConversationRename, user: User, portal: Portal,
    session_id: Annotated[str | None, Query(pattern=r"^[a-f0-9]{32}$")] = None,
) -> Response:
    portal.conversations.update_conversation(user, require_session_id(conversation_id), session_id, data.title)
    return Response(status_code=204)


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(
    conversation_id: str, user: User, portal: Portal,
    session_id: Annotated[str | None, Query(pattern=r"^[a-f0-9]{32}$")] = None,
) -> Response:
    portal.conversations.update_conversation(user, require_session_id(conversation_id), session_id, None)
    return Response(status_code=204)
