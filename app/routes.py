"""Assembles every feature's endpoints into the single /api router."""
from fastapi import APIRouter

from app.features.analysis.routes import router as analysis_router
from app.features.chat.routes import router as chat_router
from app.features.compare.routes import router as compare_router
from app.features.documents.routes import router as documents_router
from app.features.reports.routes import router as reports_router
from app.features.system.routes import router as system_router

router = APIRouter(prefix="/api", tags=["Document Portal"])
for feature_router in (
    system_router, documents_router, chat_router, analysis_router, compare_router, reports_router,
):
    router.include_router(feature_router)
