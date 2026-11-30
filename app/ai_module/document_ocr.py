"""OCR for scanned pages and photographed documents, using the OpenAI vision model.

Page images leave the server for the OpenAI API, so OCR is limited to pages that have no
extractable text, is capped per document, and needs OPENAI_API_KEY.
"""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from fastapi import HTTPException

from app.config.config import Settings

OCR_WORKERS = 4
OCR_PROMPT = (
    "Transcribe all text in this document page image exactly as written. "
    "Keep tables as Markdown tables with one row per line, and keep every value, unit, reference range "
    "and flag (such as H, L or *) in the same row as its test name. Include legible handwriting. "
    "Write [illegible] for anything you cannot read; never guess a number, unit or name. "
    "Do not summarize, interpret, correct or add anything. Output only the transcription."
)
NEEDS_OCR_DETAIL = (
    "This file needs OCR because its pages are scanned images, but OCR is not available. "
    "Set OPENAI_API_KEY (and keep MAX_OCR_PAGES above 0) or upload a text-based file."
)


def ocr_available(settings: Settings) -> bool:
    """Returns whether OCR can run with the current configuration."""
    return settings.max_ocr_pages > 0 and bool(settings.openai_api_key)


@lru_cache(maxsize=4)
def _model(api_key: str, model_name: str, timeout: int, retries: int):
    """Builds and reuses the vision-capable chat model."""
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=model_name, api_key=api_key, temperature=0, timeout=max(timeout, 60), max_retries=retries,
    )


def transcribe_image(png: bytes, settings: Settings) -> str:
    """Transcribes one page image to text."""
    from langchain_core.messages import HumanMessage

    model = _model(
        settings.openai_api_key, settings.openai_chat_model,
        settings.model_timeout_seconds, settings.model_max_retries,
    )
    encoded = base64.b64encode(png).decode("ascii")
    message = HumanMessage(content=[
        {"type": "text", "text": OCR_PROMPT},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{encoded}", "detail": "high"}},
    ])
    content = model.invoke([message]).content
    if isinstance(content, list):
        content = "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
    return content.strip()


def transcribe_pages(images: list[bytes], settings: Settings) -> list[str]:
    """Transcribes page images concurrently and returns the text in page order."""
    if not ocr_available(settings):
        raise HTTPException(422, NEEDS_OCR_DETAIL)
    if len(images) > settings.max_ocr_pages:
        raise HTTPException(
            413, f"This file has more than {settings.max_ocr_pages} scanned pages. Split it or raise MAX_OCR_PAGES.",
        )
    with ThreadPoolExecutor(max_workers=min(OCR_WORKERS, max(1, len(images)))) as pool:
        return list(pool.map(lambda png: transcribe_image(png, settings), images))
