"""Result reviews, saved reports and report export."""
from __future__ import annotations

from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Query, Response
from structlog import get_logger

from app.core.logger import LOGGER_NAME
from app.schemas import (
    DocumentWorkflow, ResultReview, ReviewDecision, SavedReport, SavedReportPage,
)
from app.features.reports.export import export_report
from app.deps import (
    Portal, User,
)

router = APIRouter()
logger = get_logger(LOGGER_NAME)


@router.get("/reviews/{review_id}", response_model=ResultReview)
def result_review(review_id: str, user: User, portal: Portal, response: Response) -> ResultReview:
    """Returns a saved report's review information."""
    response.headers["Cache-Control"] = "no-store"
    return portal.result_reviews.get(review_id, user)


@router.get("/reports", response_model=SavedReportPage)
def list_reports(
    user: User, portal: Portal, response: Response,
    q: Annotated[str, Query(max_length=200)] = "",
    workflow: DocumentWorkflow | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> SavedReportPage:
    """Lists reports."""
    response.headers["Cache-Control"] = "no-store"
    return portal.result_reviews.list_reports(user, q, workflow, offset, limit)


@router.get("/reports/{review_id}", response_model=SavedReport)
def saved_report(review_id: str, user: User, portal: Portal, response: Response) -> SavedReport:
    """Returns the saved report and its generated result."""
    response.headers["Cache-Control"] = "no-store"
    return portal.result_reviews.get_report(review_id, user)


@router.get("/reports/{review_id}/download")
def download_report(
    review_id: str,
    user: User,
    portal: Portal,
    format: Literal["pdf", "docx"] = Query("pdf"),
) -> Response:
    """Exports an owned report in the requested file format."""
    report = portal.result_reviews.get_report(review_id, user)
    content = export_report(report, format)
    filename = f"{report.workflow}_report_{report.review_id[:8]}.{format}"
    media_type = (
        "application/pdf" if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": (
                f'attachment; filename="{filename}"; filename*=UTF-8\'\'{quote(filename)}'
            ),
        },
    )


@router.put("/reviews/{review_id}", response_model=ResultReview)
def submit_result_review(
    review_id: str, decision: ReviewDecision, user: User, portal: Portal, response: Response
) -> ResultReview:
    """Saves an approval or change request for a generated report."""
    review = portal.result_reviews.decide(review_id, user, decision)
    response.headers["Cache-Control"] = "no-store"
    logger.info(
        "result_review_saved", workflow=review.workflow, status=review.status,
        message="Saved the user's review decision.",
    )
    return review
