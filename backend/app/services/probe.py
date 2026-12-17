"""Pure-Python media probing — no third-party dependency.

Extracts the cheap, reliable facts about a file by reading its header bytes
directly: image dimensions, MP4 container duration/dimensions/frame-rate, WAV
duration and PDF page count. This runs on every host, so even without FFmpeg
the engine can report a file's *real* container metadata rather than guessing
it. Anything this module cannot parse returns ``None`` and the caller falls
back to synthetic values.
"""
from __future__ import annotations

import re
import struct
import zlib
from zipfile import BadZipFile, ZipFile
import io


# ---- images ----------------------------------------------------------------
def probe_png(data: bytes) -> dict | None:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    width, height = struct.unpack(">II", data[16:24])
    return {"width": width, "height": height, "format": "png"}


def probe_gif(data: bytes) -> dict | None:
    if len(data) < 10 or data[:6] not in (b"GIF87a", b"GIF89a"):
        return None
    width, height = struct.unpack("<HH", data[6:10])
    return {"width": width, "height": height, "format": "gif"}


def probe_jpeg(data: bytes) -> dict | None:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    index = 2
    while index + 9 < len(data):
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        # SOF0..SOF15 (except DHT=C4, JPG=C8, DAC=CC) carry the frame dimensions.
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack(">HH", data[index + 5:index + 9])
            return {"width": width, "height": height, "format": "jpeg"}
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            index += 2
            continue
        segment_length = struct.unpack(">H", data[index + 2:index + 4])[0]
        index += 2 + segment_length
    return None


def probe_image(data: bytes, media_type: str = "") -> dict | None:
    for probe in (probe_png, probe_jpeg, probe_gif):
        result = probe(data)
        if result:
            return result
    return None


# ---- MP4 / ISO-BMFF --------------------------------------------------------
def _iter_boxes(data: bytes, start: int, end: int):
    index = start
    while index + 8 <= end:
        size = struct.unpack(">I", data[index:index + 4])[0]
        kind = data[index + 4:index + 8].decode("latin-1")
        header = 8
        if size == 1:  # 64-bit extended size
            if index + 16 > end:
                break
            size = struct.unpack(">Q", data[index + 8:index + 16])[0]
            header = 16
        elif size == 0:  # box extends to end of file
            size = end - index
        if size < header or index + size > end:
            break
        yield kind, index + header, index + size
        index += size


def _find(data: bytes, start: int, end: int, path: list[str]):
    for kind, body_start, body_end in _iter_boxes(data, start, end):
        if kind == path[0]:
            if len(path) == 1:
                return body_start, body_end
            found = _find(data, body_start, body_end, path[1:])
            if found:
                return found
    return None


def probe_mp4(data: bytes) -> dict | None:
    if len(data) < 16:
        return None
    head = data[4:8]
    if head not in (b"ftyp", b"moov", b"free", b"mdat", b"skip"):
        return None
    result: dict = {"format": "mp4"}

    mvhd = _find(data, 0, len(data), ["moov", "mvhd"])
    if mvhd:
        body = data[mvhd[0]:mvhd[1]]
        version = body[0]
        if version == 1:
            timescale = struct.unpack(">I", body[20:24])[0]
            duration = struct.unpack(">Q", body[24:32])[0]
        else:
            timescale = struct.unpack(">I", body[12:16])[0]
            duration = struct.unpack(">I", body[16:20])[0]
        if timescale:
            result["duration_seconds"] = round(duration / timescale, 3)
            result["timescale"] = timescale

    tkhd = _find(data, 0, len(data), ["moov", "trak", "tkhd"])
    if tkhd:
        body = data[tkhd[0]:tkhd[1]]
        version = body[0]
        # width/height are 16.16 fixed-point; they sit at byte 76 (v0) / 88 (v1).
        width_offset = 76 if version == 0 else 88
        wh = body[width_offset: width_offset + 8]
        if len(wh) == 8:
            width, height = struct.unpack(">II", wh)
            result["width"] = width >> 16
            result["height"] = height >> 16
    return result if len(result) > 1 else {"format": "mp4"}


# ---- WAV -------------------------------------------------------------------
def probe_wav(data: bytes) -> dict | None:
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    index = 12
    byte_rate = None
    data_size = None
    while index + 8 <= len(data):
        chunk_id = data[index:index + 4]
        chunk_size = struct.unpack("<I", data[index + 4:index + 8])[0]
        body = data[index + 8:index + 8 + chunk_size]
        if chunk_id == b"fmt " and len(body) >= 12:
            byte_rate = struct.unpack("<I", body[8:12])[0]
        elif chunk_id == b"data":
            data_size = chunk_size
        index += 8 + chunk_size + (chunk_size & 1)
    result: dict = {"format": "wav"}
    if byte_rate and data_size:
        result["duration_seconds"] = round(data_size / byte_rate, 3)
        result["byte_rate"] = byte_rate
    return result


# ---- PDF -------------------------------------------------------------------
def probe_pdf(data: bytes) -> dict | None:
    if not data[:5] == b"%PDF-":
        return None
    result: dict = {"format": "pdf"}
    match = re.search(rb"/Count\s+(\d+)", data)
    if match:
        result["pages"] = int(match.group(1))
    else:
        result["pages"] = len(re.findall(rb"/Type\s*/Page[^s]", data))
    return result


def extract_pdf_text(data: bytes, max_chars: int = 40000) -> str:
    """Best-effort text extraction from a PDF using only the standard library.

    Decompresses FlateDecode content streams and pulls the strings out of the
    common text-showing operators (``Tj`` / ``TJ``). It is not a full PDF
    parser — but it recovers native text from the majority of simple,
    text-based PDFs without pypdf.
    """
    chunks: list[str] = []
    total = 0
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.DOTALL):
        raw = match.group(1)
        try:
            decoded = zlib.decompress(raw)
        except zlib.error:
            decoded = raw
        for text_match in re.finditer(rb"\((?:[^()\\]|\\.)*\)", decoded):
            piece = text_match.group(0)[1:-1]
            piece = piece.replace(b"\\(", b"(").replace(b"\\)", b")").replace(b"\\\\", b"\\")
            try:
                chunks.append(piece.decode("latin-1"))
            except Exception:
                continue
            total += len(piece)
            if total > max_chars:
                break
        if total > max_chars:
            break
    return " ".join(chunks)[:max_chars]


# ---- DOCX (a zip of XML) ---------------------------------------------------
_TAG_RE = re.compile(rb"<[^>]+>")


def extract_docx_text(data: bytes, max_chars: int = 40000) -> str:
    """Read ``word/document.xml`` from a .docx (a zip) and strip the tags."""
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            target = "word/document.xml" if "word/document.xml" in names else next(
                (n for n in names if n.startswith("word/") and n.endswith(".xml")), None
            )
            if target is None:
                return ""
            xml = archive.read(target)
    except (BadZipFile, KeyError, OSError):
        return ""
    # Paragraph breaks become newlines before tags are dropped.
    xml = xml.replace(b"</w:p>", b"\n")
    text = _TAG_RE.sub(b" ", xml)
    return re.sub(rb"[ \t]{2,}", b" ", text).decode("utf-8", errors="replace").strip()[:max_chars]


def probe_document(data: bytes, media_type: str, filename: str | None) -> dict:
    """Return parsed metadata plus any recoverable text for a document."""
    name = (filename or "").lower()
    if data[:5] == b"%PDF-":
        meta = probe_pdf(data) or {"format": "pdf"}
        meta["text"] = extract_pdf_text(data)
        return meta
    if name.endswith(".docx") or media_type.endswith("wordprocessingml.document"):
        return {"format": "docx", "text": extract_docx_text(data)}
    if media_type.startswith("text/") or name.endswith((".txt", ".md", ".csv", ".json")):
        return {"format": "text", "text": data.decode("utf-8", errors="replace")[:40000]}
    return {"format": "unknown", "text": ""}


# ---- placeholder thumbnail (pure-Python PNG) -------------------------------
def make_placeholder_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    """A tiny, valid solid-colour PNG built with zlib only.

    Used as an extracted-frame / thumbnail derivative when Pillow or OpenCV is
    not installed, so the pipeline still stores a real object in SeaweedFS.
    """

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    raw = bytearray()
    for _ in range(height):
        raw.append(0)  # filter type 0
        raw.extend(bytes(rgb) * width)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)  # 8-bit truecolour
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + chunk(b"IEND", b"")
    )
