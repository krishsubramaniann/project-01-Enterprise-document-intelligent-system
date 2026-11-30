"""Lab reports, scans and photos: table rows stay together and image-only pages are OCR'd."""
import io
from types import SimpleNamespace

import fitz
import pytest
from fastapi import HTTPException
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle

from app.ai_module import document_ocr
from app.ai_module.document_ingestion import Page, ParsedDocument, chunk_pages, parse_bytes
from app.config.config import Settings

LAB_ROWS = [
    ["Test", "Result", "Unit", "Reference range", "Flag"],
    ["Hemoglobin", "13.2", "g/dL", "12.0 - 15.5", ""],
    ["LDL Cholesterol", "162", "mg/dL", "< 100", "H"],
    ["Creatinine", "0.9", "mg/dL", "0.6 - 1.1", ""],
]


def settings(**overrides):
    return Settings(openai_api_key="test-key", **overrides)


def png_bytes(width=300, height=200):
    pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, width, height), False)
    pixmap.clear_with(235)
    return pixmap.tobytes("png")


def lab_report_pdf() -> bytes:
    buffer = io.BytesIO()
    table = Table(LAB_ROWS)
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
    SimpleDocTemplate(buffer, pagesize=A4).build([table])
    return buffer.getvalue()


def scanned_pdf(pages=1) -> bytes:
    pdf = fitz.open()
    for _ in range(pages):
        page = pdf.new_page()
        page.insert_image(page.rect, stream=png_bytes(600, 800))
    return pdf.tobytes()


@pytest.fixture
def fake_ocr(monkeypatch):
    calls = []

    def transcribe(png, _settings):
        calls.append(png)
        return f"Transcribed page {len(calls)}: Hemoglobin 13.2 g/dL"

    monkeypatch.setattr(document_ocr, "transcribe_image", transcribe)
    return calls


def test_text_pdf_keeps_each_lab_row_together_as_markdown():
    document = parse_bytes("labs.pdf", lab_report_pdf(), settings())

    text = document.pages[0].text
    assert "| Hemoglobin | 13.2 | g/dL | 12.0 - 15.5 |" in text
    assert "| LDL Cholesterol | 162 | mg/dL | < 100 | H |" in text


def test_chunks_do_not_split_a_table_row():
    rows = "\n".join(f"| Analyte {i:03d} | {i}.5 | mg/dL | 1.0 - 9.0 | |" for i in range(120))
    document = ParsedDocument("labs.txt", b"x", [Page(1, "Results\n\n" + rows)])

    chunks = chunk_pages(document, chunk_size=600, overlap=50)

    assert len(chunks) > 1
    for chunk in chunks:
        for line in filter(None, chunk["text"].splitlines()):
            assert line.startswith("|") and line.endswith("|") or line == "Results", line


def test_scanned_pdf_pages_are_transcribed_by_ocr(fake_ocr):
    document = parse_bytes("scan.pdf", scanned_pdf(pages=2), settings())

    assert [page.number for page in document.pages] == [1, 2]
    assert [page.text for page in document.pages] == [
        "Transcribed page 1: Hemoglobin 13.2 g/dL", "Transcribed page 2: Hemoglobin 13.2 g/dL",
    ]
    assert len(fake_ocr) == 2 and all(png.startswith(b"\x89PNG") for png in fake_ocr)


def test_text_pages_are_not_sent_to_ocr(fake_ocr):
    document = parse_bytes("labs.pdf", lab_report_pdf(), settings())

    assert document.pages[0].text
    assert fake_ocr == []


@pytest.mark.parametrize("name,header", [("photo.png", None), ("photo.jpg", "jpeg"), ("photo.jpeg", "jpeg")])
def test_photo_uploads_are_transcribed(fake_ocr, name, header):
    image = png_bytes()
    if header:
        image = fitz.Pixmap(image).tobytes("jpeg")

    document = parse_bytes(name, image, settings())

    assert document.pages == [Page(1, "Transcribed page 1: Hemoglobin 13.2 g/dL")]


def test_image_with_wrong_content_is_rejected(fake_ocr):
    with pytest.raises(HTTPException) as error:
        parse_bytes("photo.png", b"not really a png", settings())

    assert error.value.status_code == 422
    assert fake_ocr == []


def test_scans_explain_that_ocr_needs_an_openai_key():
    for name, content in (("scan.pdf", scanned_pdf()), ("photo.png", png_bytes())):
        with pytest.raises(HTTPException) as error:
            parse_bytes(name, content, Settings(openai_api_key=""))
        assert error.value.status_code == 422
        assert "OPENAI_API_KEY" in error.value.detail


def test_ocr_page_limit_is_enforced_before_any_page_is_sent(fake_ocr):
    with pytest.raises(HTTPException) as error:
        parse_bytes("scan.pdf", scanned_pdf(pages=3), settings(max_ocr_pages=2))

    assert error.value.status_code == 413
    assert fake_ocr == []


def test_ocr_can_be_disabled_with_zero_pages(fake_ocr):
    with pytest.raises(HTTPException) as error:
        parse_bytes("scan.pdf", scanned_pdf(), settings(max_ocr_pages=0))

    assert error.value.status_code == 422
    assert fake_ocr == []


def test_long_documents_skip_table_extraction():
    document = parse_bytes("labs.pdf", lab_report_pdf(), settings(table_extraction_max_pages=0))

    assert "| Hemoglobin |" not in document.pages[0].text
    assert "Hemoglobin" in document.pages[0].text


def test_vision_request_carries_the_page_image_and_a_verbatim_prompt(monkeypatch):
    sent = []
    model = SimpleNamespace(invoke=lambda messages: sent.extend(messages) or SimpleNamespace(content="  Result 5.4  "))
    monkeypatch.setattr(document_ocr, "_model", lambda *args: model)

    text = document_ocr.transcribe_image(b"\x89PNG-bytes", settings())

    assert text == "Result 5.4"
    content = sent[0].content
    assert content[0]["text"] == document_ocr.OCR_PROMPT
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert "never guess" in document_ocr.OCR_PROMPT


class WordHashEmbeddings:
    """Deterministic bag-of-words vectors so retrieval can be tested without a model download."""
    size = 512

    def embed_query(self, text):
        import hashlib
        import math
        import re

        vector = [0.0] * self.size
        for word in re.findall(r"[a-z0-9]+", text.casefold()):
            vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % self.size] += 1.0
        norm = math.sqrt(sum(value * value for value in vector)) or 1.0
        return [value / norm for value in vector]

    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]


def test_lab_values_from_a_table_and_a_scan_are_found_with_their_source_page(tmp_path, monkeypatch):
    from app.services.document_workflows import PortalService

    monkeypatch.setattr(
        document_ocr, "transcribe_image",
        lambda png, _settings: "| Test | Result | Unit | Flag |\n| Ferritin | 8 | ng/mL | L |\n| Vitamin D | 31 | ng/mL | |",
    )
    # The toy bag-of-words embedder scores lower than a real model, so this test relaxes the similarity floor.
    portal = PortalService(settings(
        storage_dir=tmp_path / "storage", output_dir=tmp_path / "output", retrieval_min_similarity=0.1,
    ))
    monkeypatch.setattr(portal.index, "embedder", WordHashEmbeddings())
    sid = portal.create_session("owner")["session_id"]

    portal.ingest_uploads(sid, "owner", [("blood_panel.pdf", lab_report_pdf()), ("iron_scan.png", png_bytes())])

    lipid = portal.index.search(sid, "owner", "What is the LDL Cholesterol result and its flag?", k=2)[0]
    assert lipid["document"] == "blood_panel.pdf" and lipid["page"] == 1
    assert "| LDL Cholesterol | 162 | mg/dL | < 100 | H |" in lipid["text"]

    iron = portal.index.search(sid, "owner", "ferritin result ng/mL flag", k=2)[0]
    assert iron["document"] == "iron_scan.png"
    assert "| Ferritin | 8 | ng/mL | L |" in iron["text"]
