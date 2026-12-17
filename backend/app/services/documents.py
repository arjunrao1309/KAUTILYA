"""Real document intelligence (Phase 1).

Extracts text, page references, tables and document metadata from PDF, DOCX,
plain-text/CSV and (via OCR) scanned PDFs. When the dedicated libraries
(``pypdf``, ``python-docx``) are unavailable it degrades — but never silently —
to the standard-library extractors in :mod:`app.services.probe`, and the caller
records which path produced the text.

Every result is a :class:`ParsedDocument` of :class:`PageText` rows so an
observation can cite an exact page, and tables are kept as structured rows
rather than flattened into the prose.
"""
from __future__ import annotations

import io
import logging
from dataclasses import dataclass, field

from app.services import capabilities, ocr, probe

logger = logging.getLogger(__name__)


@dataclass
class PageText:
    page: int
    text: str
    tables: list[list[list[str]]] = field(default_factory=list)
    ocr_used: bool = False
    ocr_confidence: float | None = None
    image_count: int = 0


@dataclass
class ParsedDocument:
    format: str
    pages: list[PageText] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    engine: str = "unknown"
    version: str | None = None

    @property
    def text(self) -> str:
        return "\n".join(page.text for page in self.pages if page.text).strip()

    @property
    def page_count(self) -> int:
        return len(self.pages)


# ---- PDF -------------------------------------------------------------------
def _pdf(data: bytes) -> ParsedDocument | None:
    if not capabilities.detect()["pypdf"]:
        return None
    try:
        from pypdf import PdfReader  # noqa: PLC0415
        import pypdf  # noqa: PLC0415
    except Exception:
        return None

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:
        logger.info("PDF parse failed: %s", exc)
        return None

    meta: dict = {}
    try:
        info = reader.metadata or {}
        for key in ("title", "author", "producer", "creator", "subject"):
            value = info.get(key) if hasattr(info, "get") else None
            if value:
                meta[key] = str(value)
    except Exception:
        pass

    pages: list[PageText] = []
    for index, page in enumerate(reader.pages):
        try:
            text = (page.extract_text() or "").strip()
        except Exception:
            text = ""
        tables: list[list[list[str]]] = []
        try:
            extracted = page.extract_tables() or []  # pypdf >= 5.2
            tables = [
                [[(cell or "").strip() for cell in row] for row in table]
                for table in extracted
            ]
        except Exception:
            tables = []

        entry = PageText(page=index + 1, text=text, tables=tables)

        # A page with no text layer is likely a scan: rasterise embedded images
        # and OCR them, so a scanned page still yields searchable text.
        if not text and ocr.available():
            entry.image_count = _ocr_page_images(page, entry)

        pages.append(entry)

    return ParsedDocument(
        format="pdf", pages=pages, metadata=meta,
        engine="pypdf", version=getattr(pypdf, "__version__", None),
    )


def _ocr_page_images(page, entry: PageText) -> int:
    """OCR the images embedded in one PDF page, appending their text in place."""
    collected: list[str] = []
    confidences: list[float] = []
    count = 0
    try:
        images = list(getattr(page, "images", []) or [])
    except Exception:
        return 0
    for image in images:
        count += 1
        try:
            result = ocr.run(bytes(image.data))
        except Exception:
            result = None
        if result and result.text:
            collected.append(result.text)
            confidences.append(result.mean_confidence)
    if collected:
        entry.text = "\n".join(collected)
        entry.ocr_used = True
        entry.ocr_confidence = sum(confidences) / len(confidences) if confidences else None
    return count


# ---- DOCX ------------------------------------------------------------------
def _docx(data: bytes) -> ParsedDocument | None:
    if not capabilities.detect()["python_docx"]:
        return None
    try:
        import docx  # noqa: PLC0415
    except Exception:
        return None
    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        logger.info("DOCX parse failed: %s", exc)
        return None

    meta: dict = {}
    try:
        props = document.core_properties
        for key in ("title", "author", "created", "modified", "last_modified_by"):
            value = getattr(props, key, None)
            if value:
                meta[key] = str(value)
    except Exception:
        pass

    body = "\n".join(p.text for p in document.paragraphs if p.text and p.text.strip())
    tables: list[list[list[str]]] = []
    for table in document.tables:
        rows = [[" ".join(cell.text.split()) for cell in row.cells] for row in table.rows]
        if rows:
            tables.append(rows)

    page = PageText(page=1, text=body.strip(), tables=tables)
    return ParsedDocument(
        format="docx", pages=[page], metadata=meta,
        engine="python-docx", version=getattr(docx, "__version__", None),
    )


# ---- plain text family -----------------------------------------------------
def _text(data: bytes, fmt: str) -> ParsedDocument:
    text = data.decode("utf-8", errors="replace")
    return ParsedDocument(
        format=fmt, pages=[PageText(page=1, text=text.strip())], engine="stdlib", version=None,
    )


def parse(data: bytes, media_type: str, filename: str | None) -> ParsedDocument:
    """Parse a document using the best available engine.

    Tries the real library first (pypdf / python-docx), then falls back to the
    standard-library extractors. The returned ``engine`` always states which path
    was actually used, and a PDF that needed OCR is marked on its pages.
    """
    name = (filename or "").lower()
    is_pdf = data[:5] == b"%PDF-" or media_type == "application/pdf"
    is_docx = name.endswith(".docx") or media_type.endswith("wordprocessingml.document")

    if is_pdf:
        parsed = _pdf(data)
        if parsed is not None:
            return parsed
        # Standard-library fallback (no pypdf): keep whatever text we can recover.
        meta = probe.probe_pdf(data) or {"format": "pdf"}
        text = probe.extract_pdf_text(data)
        return ParsedDocument(
            format="pdf", pages=[PageText(page=1, text=text)], metadata=meta, engine="stdlib", version=None,
        )

    if is_docx:
        parsed = _docx(data)
        if parsed is not None:
            return parsed
        text = probe.extract_docx_text(data)
        return ParsedDocument(format="docx", pages=[PageText(page=1, text=text)], engine="stdlib", version=None)

    if media_type.startswith("text/") or name.endswith((".txt", ".md", ".csv", ".json", ".log")):
        fmt = "csv" if name.endswith(".csv") or media_type == "text/csv" else "text"
        return _text(data, fmt)

    return ParsedDocument(format="unknown", pages=[], engine="none", version=None)
