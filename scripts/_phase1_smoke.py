"""Ad-hoc extraction smoke test (Phase 1). Run: python scripts/_phase1_smoke.py"""
from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services import documents, ocr  # noqa: E402


def make_pdf() -> bytes:
    """A valid one-page PDF with a real xref table, so pypdf can parse it."""
    content = b"BT /F1 24 Tf 72 700 Td (SUSPICIOUS VEHICLE CHECKPOINT GATE 2) Tj ET"
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R"
        b"/Resources<</Font<</F1 5 0 R>>>>>>",
        b"<</Length " + str(len(content)).encode() + b">> stream\n" + content + b"\nendstream",
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_offset = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<</Size {len(objects) + 1}/Root 1 0 R>>\nstartxref\n{xref_offset}\n%%EOF".encode()
    return bytes(out)


def make_docx() -> bytes:
    """A real DOCX built by python-docx (with a table), to exercise the real path."""
    import docx

    document = docx.Document()
    document.add_heading("Quarterly threat assessment", level=1)
    document.add_paragraph("Two incidents were reported near the northern checkpoint.")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Route"
    table.cell(0, 1).text = "Status"
    table.cell(1, 0).text = "44"
    table.cell(1, 1).text = "Blocked"
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def text_png(text: str) -> bytes:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (700, 120), (255, 255, 255))
    ImageDraw.Draw(image).text((20, 40), text, fill=(0, 0, 0))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def scanned_pdf() -> bytes:
    """An image-only PDF (no text layer), to exercise the scanned-PDF OCR path."""
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (900, 200), (255, 255, 255))
    ImageDraw.Draw(image).text((30, 80), "CHECKPOINT GATE 2", fill=(0, 0, 0))
    buffer = io.BytesIO()
    image.save(buffer, "PDF", resolution=150)
    return buffer.getvalue()


def main() -> int:
    failures = 0

    pdf = documents.parse(make_pdf(), "application/pdf", "sample.pdf")
    print(f"PDF   engine={pdf.engine} v={pdf.version} pages={pdf.page_count}")
    for page in pdf.pages:
        print(f"  p{page.page}: {page.text[:60]!r} tables={len(page.tables)}")
    if pdf.engine != "pypdf" or "CHECKPOINT" not in pdf.text.upper():
        print("  FAIL: pypdf did not extract expected text")
        failures += 1

    scanned = documents.parse(scanned_pdf(), "application/pdf", "scan.pdf")
    print(f"SCAN  engine={scanned.engine} ocr_used={scanned.pages[0].ocr_used if scanned.pages else None}")
    if scanned.pages:
        print(f"  p1: {scanned.pages[0].text[:60]!r}")
    if not scanned.pages or not scanned.pages[0].ocr_used or "CHECKPOINT" not in scanned.text.upper():
        print("  FAIL: scanned-PDF OCR did not recover text")
        failures += 1

    docx = documents.parse(
        make_docx(),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "sample.docx",
    )
    print(f"DOCX  engine={docx.engine} v={docx.version} text={docx.text[:50]!r} "
          f"tables={len(docx.pages[0].tables) if docx.pages else 0}")
    if docx.engine != "python-docx" or "checkpoint" not in docx.text.lower():
        print("  FAIL: python-docx did not extract expected text")
        failures += 1
    if not docx.pages or not docx.pages[0].tables:
        print("  FAIL: DOCX table was not extracted")
        failures += 1

    image = text_png("CHECKPOINT GATE 2 ROUTE 44")
    result = ocr.run(image)
    print(f"OCR   available={ocr.available()} version={ocr.version()}")
    if result:
        print(f"  text={result.text!r} words={len(result.words)} lines={len(result.lines())} "
              f"conf={result.mean_confidence:.3f}")
        if result.lines():
            print(f"  line0 bbox={result.lines()[0].bbox}")
    if not result or "CHECKPOINT" not in result.text.upper():
        print("  FAIL: OCR did not read the text")
        failures += 1

    print(f"\nRESULT: {'OK' if failures == 0 else str(failures) + ' FAILURES'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
