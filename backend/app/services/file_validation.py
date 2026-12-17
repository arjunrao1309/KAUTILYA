"""Content validation for uploaded evidence (Phase 5 §21).

A declared MIME type is only a claim from the client. This module inspects the
leading bytes of the upload and checks that what the file *actually is* is
consistent with what it *says* it is — so a script cannot be smuggled in behind
an ``image/png`` label. Detection covers the evidence types the platform
accepts (images, audio, video, documents, text); an unknown or unclassifiable
file is reported, not silently trusted.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.storage.media import kind_for_media_type

GENERIC_TYPES = {"", "application/octet-stream", "binary/octet-stream", "application/unknown"}


@dataclass
class FileValidation:
    ok: bool
    declared_type: str
    detected_type: str | None
    detected_kind: str | None
    kind: str
    reason: str | None = None
    warnings: list[str] = field(default_factory=list)


def _starts_with(head: bytes, signature: bytes) -> bool:
    return head.startswith(signature)


def _sniff(head: bytes) -> tuple[str | None, str | None]:
    """Return (detected_media_type, detected_kind) from the leading bytes."""
    if len(head) < 4:
        return None, None
    if _starts_with(head, b"%PDF-"):
        return "application/pdf", "document"
    if _starts_with(head, b"\x89PNG\r\n\x1a\n"):
        return "image/png", "image"
    if _starts_with(head, b"\xff\xd8\xff"):
        return "image/jpeg", "image"
    if _starts_with(head, b"GIF87a") or _starts_with(head, b"GIF89a"):
        return "image/gif", "image"
    if _starts_with(head, b"RIFF") and head[8:12] == b"WEBP":
        return "image/webp", "image"
    if _starts_with(head, b"BM"):
        return "image/bmp", "image"
    if head[4:8] == b"ftyp":
        return "video/mp4", "video"
    if _starts_with(head, b"\x1aE\xdf\xa3"):
        return "video/x-matroska", "video"
    if _starts_with(head, b"OggS"):
        return "audio/ogg", "audio"
    if _starts_with(head, b"fLaC"):
        return "audio/flac", "audio"
    if _starts_with(head, b"RIFF") and head[8:12] == b"WAVE":
        return "audio/wav", "audio"
    if _starts_with(head, b"ID3") or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return "audio/mpeg", "audio"
    if _starts_with(head, b"PK\x03\x04") or _starts_with(head, b"PK\x05\x06"):
        return "application/zip", "document"
    if _starts_with(head, b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "application/x-ole-storage", "document"
    if _starts_with(head, b"{\\rtf"):
        return "application/rtf", "document"
    # A run of printable/whitespace bytes is treated as text.
    sample = head[:512]
    if sample and all(byte in (9, 10, 13) or 32 <= byte < 127 or byte >= 128 for byte in sample):
        return "text/plain", "text"
    return None, None


def validate(head: bytes, declared_type: str, size_bytes: int, *, max_bytes: int) -> FileValidation:
    """Check size, non-emptiness and declared-vs-actual type consistency."""
    declared = (declared_type or "").split(";", 1)[0].strip().lower()
    declared_kind = kind_for_media_type(declared or "application/octet-stream")
    detected_type, detected_kind = _sniff(head)
    result = FileValidation(
        ok=True,
        declared_type=declared or "application/octet-stream",
        detected_type=detected_type,
        detected_kind=detected_kind,
        kind=detected_kind or declared_kind,
    )

    if size_bytes <= 0:
        result.ok = False
        result.reason = "The uploaded file is empty."
        return result
    if size_bytes > max_bytes:
        result.ok = False
        result.reason = f"The uploaded file exceeds the {max_bytes // (1024 * 1024)} MiB limit."
        return result

    is_generic = declared in GENERIC_TYPES
    if detected_kind is None:
        result.warnings.append("Content type could not be confirmed from the file bytes.")
    elif not is_generic and detected_kind != declared_kind:
        result.ok = False
        result.reason = (
            f"The file content ({detected_type}) does not match its declared type ({declared})."
        )
    return result
